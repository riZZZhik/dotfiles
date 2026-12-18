"""iTerm exports portable settings without modifying native preferences or profiles."""

import json
import plistlib
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from src.apps.iterm import ITerm
from src.config import Setup


class ITermSyncTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.shared = self.root / "shared"
        self.shared.mkdir()
        self.state = self.root / "state"
        settings = {
            "shared": str(self.shared),
            "backups": str(self.root / "backups"),
            "domain": "fixture.iterm",
            "process": "fixture-iterm",
            "profiles": "native",
        }
        self.adapter = ITerm(Setup(self.root, {"iterm": settings}, {"state": "state"}, (), ()))
        self.template = {
            "Preferences": {
                "New Bookmarks": [
                    {"Guid": "profile-1", "Name": "Private host", "Normal Font": "Fixture 12"}
                ]
            }
        }
        self.dynamic = self.adapter.profiles / "dynamic.json"
        (self.shared / "settings.json").write_text(json.dumps(self.template))
        self.native = {
            "Default Bookmark Guid": "local-guid",
            "TabViewType": 2,
            "Window Frame": "/Users/fixture/private",
            "New Bookmarks": [
                {
                    "Guid": "local-guid",
                    "Name": "Private host",
                    "Normal Font": "Fixture 14",
                    "Transparency": 0.4,
                    "Has Hotkey": True,
                    "Command": "ssh private-host",
                    "Custom Directory": "/Users/fixture/private",
                    "Keyboard Map": {"shortcut": {"Action": 27, "Text": "local-guid"}},
                    "Background Color": {
                        "Red Component": 0.1,
                        "Green Component": 0.2,
                        "Blue Component": 0.3,
                    },
                }
            ],
        }
        mock = patch.object(
            self.adapter,
            "read_preferences",
            side_effect=lambda: (
                deepcopy(self.native),
                plistlib.dumps(self.native, fmt=plistlib.FMT_BINARY),
            ),
        )
        mock.start()
        self.addCleanup(mock.stop)

    def test_export_is_read_only_to_app_and_keeps_ids_paths_commands_private(self):
        self.dynamic.parent.mkdir()
        self.dynamic.write_text(
            json.dumps(
                {
                    "Profiles": [
                        {
                            "Guid": "shared-remote",
                            "Name": "Remote",
                            "Dynamic Profile Parent GUID": "local-guid",
                            "Has Hotkey": False,
                            "Command": "ssh private-host",
                            "Bound Hosts": ["&ssh*", "private-host"],
                        }
                    ]
                }
            )
        )
        before = self.dynamic.read_bytes()
        native = deepcopy(self.native)
        with patch("src.apps.iterm.subprocess.run") as run:
            self.adapter.sync()
            run.assert_not_called()
        self.assertEqual(before, self.dynamic.read_bytes())
        self.assertEqual(native, self.native)
        exported = json.loads((self.shared / "settings.json").read_text())["Preferences"]
        self.assertEqual(exported["TabViewType"], 2)
        profile = exported["New Bookmarks"][0]
        self.assertEqual(profile["Normal Font"], "Fixture 14")
        self.assertEqual(profile["Keyboard Map"]["shortcut"]["Text"], "profile-1")
        self.assertEqual(profile["Guid"], "profile-1")
        imported = self.adapter.merged(self.native, exported, {})[0]
        self.assertEqual(
            imported["New Bookmarks"][0]["Background Color"], profile["Background Color"]
        )
        self.assertEqual(imported["New Bookmarks"][0]["Guid"], "local-guid")
        self.assertEqual(imported["New Bookmarks"][0]["Command"], "ssh private-host")
        text = (self.shared / "settings.json").read_text()
        for excluded in ("local-guid", "private-host", "/Users/fixture"):
            self.assertNotIn(excluded, text)
        self.assertFalse((self.state / "iterm/preferences.plist").exists())
        before = (self.shared / "settings.json").stat().st_mtime_ns
        self.adapter.sync()
        self.assertEqual(before, (self.shared / "settings.json").stat().st_mtime_ns)
        self.assertFalse((self.state / "iterm/installed").exists())

    def test_equal_export_preserves_formatting_order_and_modification_time(self):
        self.adapter.sync()
        target = self.shared / "settings.json"
        values = json.loads(target.read_text())
        target.write_text(json.dumps(values, sort_keys=True, separators=(",", ":")))
        before = (target.read_bytes(), target.stat().st_mtime_ns)
        self.adapter.sync()
        self.assertEqual(before, (target.read_bytes(), target.stat().st_mtime_ns))
        self.native["TabViewType"] = 0
        self.adapter.sync()
        self.assertEqual(json.loads(target.read_text())["Preferences"]["TabViewType"], 0)

    def test_machine_state_stays_private_and_existing_snapshot_is_preserved(self):
        machine = {
            "NoSyncRecordedVariables": {"hostname": "fixture-machine"},
            "NoSyncSavedWindowPositions": {"window": "{42, 84}"},
            "NoSyncBFPRecents": ["private-arrangement"],
            "NoSyncAllAppVersions": ["fixture-version"],
            "NoSyncFutureState": {"opaque": 123},
            "NSWindow Frame Preferences": "{42, 84}",
            "NSToolbar Configuration com.apple.NSColorPanel": {"TB Is Shown": True},
            "NSRecentDocuments": ["file:///Volumes/private/document"],
            "Window Arrangements": {"private-arrangement": {"Screen": 3}},
            "Default Arrangement Name": "private-arrangement",
            "iTerm Version": "fixture-version",
            "HotkeyMigratedFromSingleToMulti": True,
            "AitermURL": "https://private-provider.invalid/v1",
            "Background Image Location": "/Volumes/private/background.png",
            "Local Helper": "/opt/private/helper",
        }
        self.native.update(machine)
        profile = self.native["New Bookmarks"][0]
        profile.update({"Screen": 3, "Space": 7, "Window Frame": "{42, 84}"})
        native = deepcopy(self.native)
        snapshot = self.state / "iterm/preferences.plist"
        snapshot.parent.mkdir(parents=True)
        snapshot.write_bytes(b"existing recovery data")
        snapshot.chmod(0o600)
        previous = (snapshot.read_bytes(), snapshot.stat())
        self.adapter.sync()
        exported = json.loads((self.shared / "settings.json").read_text())["Preferences"]
        self.assertTrue(set(machine).isdisjoint(exported))
        public_profile = exported["New Bookmarks"][0]
        for key in ("Screen", "Space", "Window Frame"):
            self.assertNotIn(key, public_profile)
        self.assertEqual(public_profile["Normal Font"], "Fixture 14")
        self.assertEqual(public_profile["Transparency"], 0.4)
        self.assertEqual(public_profile["Keyboard Map"]["shortcut"]["Text"], "profile-1")
        self.assertEqual(snapshot.read_bytes(), previous[0])
        self.assertEqual(snapshot.stat().st_mtime_ns, previous[1].st_mtime_ns)
        self.assertEqual(snapshot.stat().st_mode, previous[1].st_mode)
        self.assertEqual(self.native, native)
        receiver = deepcopy(native)
        receiver["NoSyncRecordedVariables"] = {"hostname": "another-fixture"}
        receiver["New Bookmarks"][0].update({"Screen": 1, "Space": 2})
        restored = self.adapter.merged(receiver, exported, {})[0]
        self.assertEqual(restored["NoSyncRecordedVariables"], receiver["NoSyncRecordedVariables"])
        self.assertEqual(restored["New Bookmarks"][0]["Screen"], 1)
        self.assertEqual(restored["New Bookmarks"][0]["Space"], 2)
        before = (self.shared / "settings.json").stat().st_mtime_ns
        self.adapter.sync()
        self.assertEqual(before, (self.shared / "settings.json").stat().st_mtime_ns)

    def test_export_needs_no_template_and_captures_new_fields_and_all_profiles(self):
        (self.shared / "settings.json").unlink()
        self.native["Personal Global Option"] = True
        self.native["New Bookmarks"][0]["Personal Profile Option"] = 42
        self.native["New Bookmarks"].append(
            {"Guid": "second-guid", "Name": "Second", "Normal Font": "Fixture 16"}
        )
        self.adapter.sync()
        exported = json.loads((self.shared / "settings.json").read_text())["Preferences"]
        self.assertTrue(exported["Personal Global Option"])
        self.assertEqual(exported["New Bookmarks"][0]["Personal Profile Option"], 42)
        self.assertEqual(len(exported["New Bookmarks"]), 2)
        del self.native["Personal Global Option"]
        self.adapter.sync()
        self.assertNotIn(
            "Personal Global Option",
            json.loads((self.shared / "settings.json").read_text())["Preferences"],
        )

    def test_install_copies_once_preserves_native_identity_and_local_values(self):
        imported = []

        def run(args, **kwargs):
            if args[0] == "pgrep":
                return SimpleNamespace(returncode=1)
            self.assertEqual(args[:2], ["defaults", "import"])
            imported.append(plistlib.loads(Path(args[-1]).read_bytes()))
            self.native = imported[-1]
            return SimpleNamespace(returncode=0)

        with patch("src.apps.iterm.subprocess.run", side_effect=run):
            self.adapter.install()
        self.assertEqual(len(imported), 1)
        profile = imported[0]["New Bookmarks"][0]
        self.assertEqual(profile["Guid"], "local-guid")
        self.assertEqual(profile["Command"], "ssh private-host")
        self.assertEqual(profile["Normal Font"], "Fixture 12")
        self.assertTrue((self.state / "iterm/installed").exists())
        self.assertFalse(self.dynamic.exists())
        with patch.object(self.adapter, "copy_settings") as copy:
            self.adapter.install()
            copy.assert_not_called()
        self.assertFalse(self.dynamic.exists())

    def test_running_app_blocks_initial_copy_without_writing_or_marking_complete(self):
        with (
            patch("src.apps.iterm.subprocess.run", return_value=SimpleNamespace(returncode=0)),
            self.assertRaisesRegex(RuntimeError, "Quit iTerm normally"),
        ):
            self.adapter.install()
        self.assertFalse(self.dynamic.exists())
        self.assertFalse(self.state.exists())

    def test_generated_profile_does_not_skip_first_copy_without_marker(self):
        self.dynamic.parent.mkdir()
        self.dynamic.write_text('{"Profiles":[]}')
        with patch.object(self.adapter, "copy_settings") as copy:
            self.adapter.install()
            copy.assert_called_once_with()
        self.assertTrue((self.state / "iterm/installed").exists())

    def test_missing_native_profile_does_not_erase_saved_settings(self):
        self.native["New Bookmarks"] = []
        before = (self.shared / "settings.json").read_bytes()
        raw = plistlib.dumps(self.native, fmt=plistlib.FMT_BINARY)
        with (
            patch.object(
                self.adapter, "read_preferences", ITerm.read_preferences.__get__(self.adapter)
            ),
            patch("src.apps.iterm.subprocess.run", return_value=SimpleNamespace(stdout=raw)),
            self.assertRaisesRegex(RuntimeError, "Open iTerm once"),
        ):
            self.adapter.sync()
        self.assertEqual(before, (self.shared / "settings.json").read_bytes())

    def test_no_hotkey_is_exported_without_creating_one(self):
        self.native["New Bookmarks"][0]["Has Hotkey"] = False
        self.adapter.sync()
        settings = json.loads((self.shared / "settings.json").read_text())
        self.assertFalse(settings["Preferences"]["New Bookmarks"][0]["Has Hotkey"])
        native = self.adapter.merged(self.native, settings["Preferences"], {})[0]
        self.assertEqual(len(native["New Bookmarks"]), 1)

    def test_watches_native_and_shared_inputs(self):
        self.assertEqual(
            self.adapter.WATCH_PATHS,
            (self.adapter.PREFERENCES, self.dynamic.parent, self.adapter.preset),
        )
        self.assertNotIn(self.shared, self.adapter.WATCH_PATHS)

    def test_custom_preferences_folder_remains_usable_for_exports(self):
        self.native["LoadPrefsFromCustomFolder"] = True
        self.native["PrefsCustomFolder"] = "/Users/fixture/private-settings"
        raw = plistlib.dumps(self.native, fmt=plistlib.FMT_BINARY)
        with patch("src.apps.iterm.subprocess.run", return_value=SimpleNamespace(stdout=raw)):
            data, _ = ITerm.read_preferences(self.adapter)
        self.assertTrue(data["LoadPrefsFromCustomFolder"])
        self.adapter.sync()
        public = (self.shared / "settings.json").read_text()
        self.assertNotIn("PrefsCustomFolder", public)
        self.assertNotIn("/Users/fixture", public)

    def import_native(self, args, **kwargs):
        if args[0] == "pgrep":
            return SimpleNamespace(returncode=1)
        self.assertEqual(args[:2], ["defaults", "import"])
        self.native = plistlib.loads(Path(args[-1]).read_bytes())

    def pull(self, key, value):
        data = json.loads(self.adapter.preset.read_text())
        data["Preferences"][key] = value
        self.adapter.preset.write_text(json.dumps(data))
        return self.adapter.preset.read_bytes()

    def test_pull_waits_for_closed_apply_and_verified_backup(self):
        self.adapter.sync()
        pulled = self.pull("TabViewType", 4)
        with self.assertRaisesRegex(RuntimeError, "install apply"):
            self.adapter.sync()
        with (
            patch("src.apps.iterm.subprocess.run", return_value=SimpleNamespace(returncode=0)),
            self.assertRaisesRegex(RuntimeError, "Quit iTerm"),
        ):
            self.adapter.apply()
        self.assertEqual(self.adapter.preset.read_bytes(), pulled)
        original = deepcopy(self.native)
        with patch("src.apps.iterm.subprocess.run", side_effect=self.import_native):
            self.adapter.apply()
        self.assertEqual(self.native, {**original, "TabViewType": 4})
        (backup,) = self.adapter.BACKUPS.iterdir()
        self.assertEqual(plistlib.loads(backup.read_bytes()), original)
        self.adapter.sync()
        self.assertEqual(self.adapter.preset.read_bytes(), pulled)

    def test_two_sided_edits_require_agreement(self):
        self.adapter.sync()
        self.native["TabViewType"] = 3
        pulled = self.pull("TabViewType", 4)
        with patch("src.apps.iterm.subprocess.run") as run:
            for operation in (self.adapter.sync, self.adapter.apply):
                with self.assertRaisesRegex(RuntimeError, "conflict"):
                    operation()
            self.assertEqual(self.adapter.preset.read_bytes(), pulled)
            self.native["TabViewType"] = 4
            self.adapter.sync()
            run.assert_not_called()
        self.native["TabViewType"] = 5
        self.adapter.sync()
        self.assertEqual(
            json.loads(self.adapter.preset.read_text())["Preferences"]["TabViewType"], 5
        )

    def test_ids_survive_reordering_and_renames(self):
        self.native["New Bookmarks"].append({"Name": "Two", "Guid": "second"})
        self.adapter.sync()
        self.native["New Bookmarks"].reverse()
        self.native["New Bookmarks"][1]["Name"] = "Renamed"
        self.adapter.sync()
        saved = json.loads(self.adapter.preset.read_text())["Preferences"]
        self.assertEqual([p["Guid"] for p in saved["New Bookmarks"]], ["profile-2", "profile-1"])
        saved["New Bookmarks"][1]["Name"] = "Changed elsewhere"
        self.pull("New Bookmarks", saved["New Bookmarks"])
        with patch("src.apps.iterm.subprocess.run", side_effect=self.import_native):
            self.adapter.apply()
        self.assertEqual(self.native["New Bookmarks"][1]["Command"], "ssh private-host")
        self.assertEqual(self.native["New Bookmarks"][1]["Name"], "Changed elsewhere")

    def test_dynamic_profile_round_trip_stays_file_owned(self):
        self.dynamic.parent.mkdir()
        self.dynamic.write_text(
            json.dumps({"Profiles": [{"Guid": "remote", "Name": "Remote", "Command": "local"}]})
        )
        self.adapter.sync()
        self.pull("TabViewType", 4)
        with patch("src.apps.iterm.subprocess.run", side_effect=self.import_native):
            self.adapter.apply()
        self.assertEqual(len(self.native["New Bookmarks"]), 1)
        self.assertIn("local", self.dynamic.read_text())
        self.assertNotIn("Command", self.adapter.preset.read_text())

    def test_real_preset_survives_fresh_import_and_export(self):
        preset = Path(__file__).resolve().parents[1] / "config/iterm2/settings.json"
        if not preset.exists():
            self.skipTest("Preset omitted")
        data = json.loads(preset.read_text())
        self.adapter.preset.write_bytes(preset.read_bytes())
        self.native = {
            "New Bookmarks": [
                {"Guid": "own", "Name": data["Preferences"]["New Bookmarks"][0]["Name"]}
            ]
        }
        with patch("src.apps.iterm.subprocess.run", side_effect=self.import_native):
            self.adapter.install()
        self.adapter.sync()
        self.assertEqual(json.loads(self.adapter.preset.read_text()), data)

    def test_incoming_private_field_or_failed_verification_preserves_baseline(self):
        self.adapter.sync()
        before = self.adapter.fingerprints.read_bytes()
        self.pull("Command", "not portable")
        with patch(
            "src.apps.iterm.subprocess.run", return_value=SimpleNamespace(returncode=1)
        ) as run:
            with self.assertRaisesRegex(ValueError, "Private fields"):
                self.adapter.apply()
            self.assertTrue(all(c.args[0][0] == "pgrep" for c in run.call_args_list))
            self.pull("TabViewType", 4)
            data = json.loads(self.adapter.preset.read_text())
            del data["Preferences"]["Command"]
            self.adapter.preset.write_text(json.dumps(data))
            with self.assertRaisesRegex(RuntimeError, "round-trip"):
                self.adapter.apply()
        self.assertEqual(self.adapter.fingerprints.read_bytes(), before)

    def test_pull_updates_dynamic_file_without_copying_local_commands(self):
        self.dynamic.parent.mkdir()
        self.dynamic.write_text(
            json.dumps(
                {
                    "Profiles": [
                        {
                            "Guid": "remote",
                            "Name": "Remote",
                            "Command": "local",
                            "Normal Font": "Old",
                        }
                    ]
                }
            )
        )
        self.adapter.sync()
        data = json.loads(self.adapter.preset.read_text())["Preferences"]
        data["New Bookmarks"][1]["Normal Font"] = "New"
        self.pull("New Bookmarks", data["New Bookmarks"])
        with patch("src.apps.iterm.subprocess.run", side_effect=self.import_native):
            self.adapter.apply()
        self.assertEqual(len(self.native["New Bookmarks"]), 1)
        profile = json.loads(self.dynamic.read_text())["Profiles"][0]
        self.assertEqual(profile["Command"], "local")
        self.assertEqual(profile["Normal Font"], "New")
        self.assertTrue(list(self.adapter.BACKUPS.glob("dynamic-*.json")))
        self.assertNotIn("Command", self.adapter.preset.read_text())

    def test_import_of_multiple_dynamic_profiles_ignores_filename_order(self):
        profiles = self.template["Preferences"]["New Bookmarks"]
        for number in [2, 3]:
            profiles.append(
                {
                    "Guid": f"profile-{number}",
                    "Name": f"dynamic {number}",
                    "Is Dynamic Profile": True,
                }
            )
        self.adapter.preset.write_text(json.dumps(self.template))
        with (
            patch("src.apps.iterm.subprocess.run", side_effect=self.import_native),
            patch("src.apps.iterm.uuid.uuid4", side_effect=["Z", "A"]),
        ):
            self.adapter.install()
        self.assertEqual(len(self.native["New Bookmarks"]), 1)
        self.adapter.sync()
        data = json.loads(self.adapter.preset.read_text())
        self.assertEqual(
            {p["Name"]: p["Guid"] for p in data["Preferences"]["New Bookmarks"]},
            {p["Name"]: p["Guid"] for p in profiles},
        )

    def test_sparse_dynamic_file_keeps_inherited_native_values(self):
        self.dynamic.parent.mkdir()
        source = {
            "Guid": "remote",
            "Name": "Remote",
            "Command": "local",
            "Transparency": 0.200000003,
            "Columns": 100,
            "Rows": 21,
        }
        self.dynamic.write_text(json.dumps({"Profiles": [source]}))
        self.native["New Bookmarks"].append(
            {
                "Guid": "remote",
                "Name": "Remote",
                "Is Dynamic Profile": True,
                "Normal Font": "Inherited",
                "Rows": 20,
                "Transparency": 0.2,
            }
        )
        self.adapter.sync()
        data = json.loads(self.adapter.preset.read_text())["Preferences"]
        self.assertEqual(data["New Bookmarks"][1]["Normal Font"], "Inherited")
        self.assertEqual(data["New Bookmarks"][1]["Columns"], 100)
        self.assertEqual(data["New Bookmarks"][1]["Rows"], 21)
        self.assertEqual(data["New Bookmarks"][1]["Transparency"], 0.2)
        data["New Bookmarks"][1]["Rows"] = 30
        self.pull("New Bookmarks", data["New Bookmarks"])
        with patch("src.apps.iterm.subprocess.run", side_effect=self.import_native):
            self.adapter.apply()
        self.assertEqual(json.loads(self.dynamic.read_text())["Profiles"], [{**source, "Rows": 30}])
        self.assertEqual(len(self.native["New Bookmarks"]), 2)
        self.assertTrue(self.native["New Bookmarks"][1]["Is Dynamic Profile"])
        self.assertEqual(self.native["New Bookmarks"][1]["Rows"], 30)

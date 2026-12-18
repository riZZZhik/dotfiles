"""VS Code initialization is explicit and daemon exports never write to the app."""

import json
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

import json5

from src import apps
from src.apps.vscode import VSCode
from src.config import Setup


class VSCodeSyncTests(unittest.TestCase):
    def setUp(self):
        platform_patch = patch("sys.platform", "darwin")
        platform_patch.start()
        self.addCleanup(platform_patch.stop)
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.shared = self.root / "shared"
        self.shared.mkdir()
        for name in ("settings.jsonc", "extras.jsonc"):
            (self.shared / name).write_text("{}\n")
        (self.shared / "keybindings.json").write_text("[]\n")
        (self.shared / "extensions.txt").write_text("# Empty fixture.\n")
        self.state = self.root / "state"
        settings = {
            "shared": str(self.shared),
            "private": str(self.root / "private/settings.local.jsonc"),
            "user": str(self.root / "user"),
            "extensions": str(self.root / "extensions.json"),
            "backups": str(self.root / "backups"),
            "cli": "fixture-code",
            "extension_timeout_seconds": 1,
        }
        self.setup = Setup(
            self.root,
            {"vscode": settings},
            {"state": "state", "enabled": False},
            ("vscode",),
            (),
        )
        mock = patch.object(apps, "install_agent")
        mock.start()
        self.addCleanup(mock.stop)
        self.adapter = VSCode(self.setup)
        self.adapter.USER.mkdir()
        self.adapter.EXTENSIONS.write_text("[]")
        (self.adapter.USER / "settings.json").write_text("{}\n")

    def snapshot_app(self):
        files = [self.adapter.EXTENSIONS, *self.adapter.USER.rglob("*")]
        return {
            p: (p.read_bytes(), p.stat().st_mtime_ns, p.stat().st_mode)
            for p in files
            if p.is_file()
        }

    def test_commented_splits_preserve_layout_regions_and_private_boundaries(self):
        (self.shared / "settings.jsonc").write_text(
            '{\n  // #region Preset\n  "editor.fontSize": 12, // unchanged note\n  // #endregion\n}'
        )
        (self.shared / "extras.jsonc").write_text('{"window.title":"old"}')
        self.adapter.PRIVATE.parent.mkdir()
        self.adapter.PRIVATE.write_text(
            '{"company.option":"old","company.retired":"retired-identifier",'
            '"http.proxySupport":"on"}'
        )
        source = """{
  // #region Editor appearance
  // Machine-only note
  "company.option": "private-identifier", // machine-only inline note

  // Keep this paragraph.
  "editor.fontSize": 18, // Public inline note

  // A private-identifier must not appear in this public comment.
  // retired-identifier
  "editor.fontFamily": "Fixture Mono",
  // #endregion

  // #region Window appearance
  "window.title": "Fixture title",
  // #endregion

  // #region Credentials
  // credential-only note
  "extension.apiKey": "synthetic-secret",
  // #endregion

  // Filtering also keeps retained array-item comments.
  "settingsSync.ignoredSettings": [
    "company.option", // private-identifier
    // Keep this item.
    "public.option"
  ]
}
"""
        (self.adapter.USER / "settings.json").write_text(source)
        (self.adapter.USER / "keybindings.json").write_text("""[
  // #region Shortcuts
  // Machine shortcut note
  {"key":"ctrl+x","command":"fixture.private","args":"/Users/fixture/private"},

  // Editor shortcut note
  {"key":"ctrl+k", "command":"fixture.public"}, // Public shortcut inline note
  // #endregion
]
""")
        before = self.snapshot_app()
        self.adapter.sync()
        self.assertEqual(before, self.snapshot_app())
        main = (self.shared / "settings.jsonc").read_text()
        extras = (self.shared / "extras.jsonc").read_text()
        shortcuts = (self.shared / "keybindings.json").read_text()
        private = self.adapter.PRIVATE.read_text()
        for text in (main, extras, shortcuts):
            self.assertEqual(text.count("// #region"), text.count("// #endregion"))
            for excluded in (
                "private-identifier",
                "retired-identifier",
                "synthetic-secret",
                "Machine-only note",
                "machine-only inline note",
                "credential-only note",
                "Machine shortcut note",
                "Credentials",
                "/Users/fixture",
                "company.option",
            ):
                self.assertNotIn(excluded, text)
        self.assertIn("// #region Preset", main)
        self.assertIn('"editor.fontSize": 18, // unchanged note', main)
        self.assertNotIn("Keep this paragraph", main)
        self.assertNotIn("Keep this item", main)
        self.assertNotIn("Window appearance", extras)
        self.assertEqual(json5.loads(extras), {"window.title": "Fixture title"})
        self.assertIn("synthetic-secret", private)
        self.assertIn("// Machine-only note", private)
        self.assertIn("// credential-only note", private)
        self.assertEqual(json5.loads(private)["company.option"], "private-identifier")
        self.assertNotIn("// Editor shortcut note", shortcuts)
        self.assertEqual(json5.loads(shortcuts), [{"key": "ctrl+k", "command": "fixture.public"}])
        local = self.state / "vscode/keybindings.local.json"
        self.assertIn("// Machine shortcut note", local.read_text())
        self.assertEqual(local.stat().st_mode & 0o777, 0o600)
        redactions = self.state / "vscode/comment-redactions.json"
        self.assertFalse(redactions.exists())
        self.assertNotIn("synthetic-secret", self.adapter.key_file.read_text())
        self.assertEqual(self.adapter.PRIVATE.stat().st_mode & 0o777, 0o600)
        outputs = [*(self.shared.iterdir()), self.adapter.PRIVATE, local]
        saved = {p: (p.read_bytes(), p.stat().st_mtime_ns) for p in outputs if p.is_file()}
        self.adapter.sync()
        self.assertEqual(saved, {p: (p.read_bytes(), p.stat().st_mtime_ns) for p in saved})
        self.adapter.copy_settings()
        self.assertEqual(len(json5.loads((self.adapter.USER / "keybindings.json").read_text())), 2)

    def test_first_copy_remembers_private_names_across_missing_checkout(self):
        self.adapter.PRIVATE.parent.mkdir()
        self.adapter.PRIVATE.write_text('{"company.option":"fixture"}')
        self.adapter.install()
        self.adapter.PRIVATE.parent.rename(self.root / "offline")
        self.adapter.sync()
        public = (self.shared / "settings.jsonc").read_text()
        self.assertNotIn("company.option", public)
        self.assertNotIn("fixture", public)
        fallback = self.state / "vscode/settings.local.jsonc"
        self.assertEqual(json5.loads(fallback.read_text())["company.option"], "fixture")
        self.assertEqual(json.loads(self.adapter.key_file.read_text()), ["company.option"])

    def test_local_paths_in_keys_proxy_and_nested_comments_stay_local(self):
        (self.adapter.USER / "settings.json").write_text(
            '{"http.proxyStrictSSL":false, "http.proxySupport":"on",'
            '"yaml.schemas":{"file:///Users/fixture/schema":"example"},'
            '"editor.option":{"nested": /* app-only note */ true}}'
        )
        self.adapter.sync()
        public = (self.shared / "settings.jsonc").read_text()
        self.assertNotIn("app-only", public)
        self.assertEqual(json5.loads(public), {"editor.option": {"nested": True}})
        self.assertEqual(
            set(json.loads(self.adapter.key_file.read_text())),
            {"yaml.schemas", "http.proxyStrictSSL", "http.proxySupport"},
        )

    def test_failed_install_and_agent_retry_preserve_requested_extensions(self):
        setup = replace(self.setup, apps=("vscode",), sync={"state": "state", "enabled": True})
        requested = self.shared / "extensions.txt"
        requested.write_text("a.extension\nb.extension\n")
        self.adapter.EXTENSIONS.write_text('[{"identifier":{"id":"a.extension"}}]')
        with (
            patch("src.apps.vscode.subprocess.run", side_effect=RuntimeError("failed")),
            self.assertRaisesRegex(RuntimeError, "failed"),
        ):
            apps.sync_apps(setup, "install")
        with self.assertRaisesRegex(RuntimeError, "Finish ./install"):
            apps.sync_apps(setup, "sync")
        self.assertEqual(requested.read_text(), "a.extension\nb.extension\n")
        self.adapter.EXTENSIONS.write_text(
            '[{"identifier":{"id":"a.extension"}},{"identifier":{"id":"b.extension"}}]'
        )
        apps.sync_apps(setup, "install")
        apps.sync_apps(setup, "sync")
        self.assertTrue(self.adapter.marker.exists())

    def test_invalid_private_keys_stop_export(self):
        redactions = self.adapter.key_file
        redactions.parent.mkdir(parents=True)
        redactions.write_text('{"unexpected":"shape"}')
        before = {p: p.read_bytes() for p in self.shared.iterdir()}
        with self.assertRaisesRegex(ValueError, "private key list"):
            self.adapter.sync()
        self.assertEqual(before, {p: p.read_bytes() for p in self.shared.iterdir()})

    def test_invalid_or_duplicate_source_keeps_existing_exports(self):
        for name, source in (
            ("settings.json", '{"extension.apiKey":"first", "extension.apiKey":"second"}'),
            ("settings.json", '{"editor.fontSize":18, broken'),
            ("keybindings.json", '[{"key":"ctrl+k","command":"first","command":"second"}]'),
            ("settings.local.jsonc", '{"extension.apiKey":"first","extension.apiKey":"second"}'),
            ("extras.jsonc", '{"window.title":"first","window.title":"second"}'),
        ):
            with self.subTest(name=name, source=source):
                (self.adapter.USER / "settings.json").write_text("{}")
                (self.adapter.USER / "keybindings.json").write_text("[]")
                self.adapter.PRIVATE.unlink(missing_ok=True)
                (self.shared / "extras.jsonc").write_text("{}")
                target = (
                    self.adapter.PRIVATE
                    if name == "settings.local.jsonc"
                    else self.shared / name
                    if name == "extras.jsonc"
                    else self.adapter.USER / name
                )
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(source)
                before = {p: p.read_bytes() for p in self.shared.iterdir()}
                with self.assertRaisesRegex(ValueError, "Invalid JSONC"):
                    self.adapter.sync()
                self.assertEqual(before, {p: p.read_bytes() for p in self.shared.iterdir()})

    def test_export_updates_repository_and_preserves_app_and_private_values(self):
        (self.shared / "settings.jsonc").write_text('{"obsolete":true,"editor.fontSize":12}')
        (self.shared / "extras.jsonc").write_text('{"window.title":"old"}')
        self.adapter.PRIVATE.parent.mkdir()
        self.adapter.PRIVATE.write_text('{"company.setting":"old"}')
        values = {
            "editor.fontSize": 18,
            "window.title": "new",
            "company.setting": "local",
            "extension.apiKey": "synthetic-secret",
            "python.path": "/Users/fixture/python",
            "remote.SSH.remotePlatform": {"private-host": "linux"},
            "settingsSync.ignoredSettings": ["company.setting"],
        }
        (self.adapter.USER / "settings.json").write_text(json.dumps(values))
        (self.adapter.USER / "keybindings.json").write_text(
            json.dumps(
                [
                    {"key": "ctrl+k", "command": "portable", "args": self.shared.as_uri()},
                    {"key": "ctrl+p", "command": "local", "args": "/Users/fixture/script"},
                ]
            )
        )
        (self.shared / "extensions.txt").write_text("repo.only\n")
        self.adapter.EXTENSIONS.write_text(json.dumps([{"identifier": {"id": "Local.Extension"}}]))
        before = self.snapshot_app()
        with patch("src.apps.vscode.subprocess.run") as run:
            self.adapter.sync()
            run.assert_not_called()
        self.assertEqual(before, self.snapshot_app())
        exported = json5.loads((self.shared / "settings.jsonc").read_text())
        self.assertEqual(exported, {"editor.fontSize": 18, "settingsSync.ignoredSettings": []})
        self.assertEqual(
            json5.loads((self.shared / "extras.jsonc").read_text()), {"window.title": "new"}
        )
        self.assertEqual(
            json5.loads(self.adapter.PRIVATE.read_text())["extension.apiKey"], "synthetic-secret"
        )
        public = "".join(p.read_text() for p in self.shared.iterdir())
        for excluded in ("synthetic-secret", "/Users/fixture", "private-host", "company.setting"):
            self.assertNotIn(excluded, public)
        self.assertEqual(
            json.loads((self.shared / "keybindings.json").read_text()),
            [{"key": "ctrl+k", "command": "portable", "args": "${vscodeDir}"}],
        )
        self.assertIn("local.extension", (self.shared / "extensions.txt").read_text())
        self.assertNotIn("repo.only", (self.shared / "extensions.txt").read_text())
        self.assertFalse((self.state / "vscode/installed").exists())
        self.assertEqual(
            json.loads((self.state / "vscode/keybindings.local.json").read_text())[0]["command"],
            "local",
        )
        exports = {p: p.stat().st_mtime_ns for p in self.shared.iterdir()}
        self.adapter.sync()
        self.assertEqual(exports, {p: p.stat().st_mtime_ns for p in self.shared.iterdir()})

    def test_missing_app_input_keeps_all_exports(self):
        for missing in (self.adapter.EXTENSIONS, self.adapter.USER / "settings.json"):
            with self.subTest(missing=missing):
                original = missing.read_bytes()
                missing.unlink()
                before = {p: p.read_bytes() for p in self.shared.iterdir()}
                with self.assertRaises(FileNotFoundError):
                    self.adapter.sync()
                self.assertEqual(before, {p: p.read_bytes() for p in self.shared.iterdir()})
                missing.write_bytes(original)

    def test_equal_exports_preserve_comments_order_and_modification_times(self):
        (self.adapter.USER / "settings.json").write_text(
            '{"editor.fontSize":14,"editor.fontFamily":"Fixture"}'
        )
        settings = self.shared / "settings.jsonc"
        settings.write_text(
            '// Keep this comment\n{ "editor.fontFamily": "Fixture", "editor.fontSize": 14 }\n'
        )
        bindings = self.shared / "keybindings.json"
        bindings.write_text("[ ]\n")
        extensions = self.shared / "extensions.txt"
        extensions.write_text("# Keep this inventory comment\nB.Extension\na.extension\n")
        self.adapter.EXTENSIONS.write_text(
            '[{"identifier":{"id":"a.extension"}}, {"identifier":{"id":"b.extension"}}]'
        )
        files = [settings, bindings, extensions, self.shared / "extras.jsonc"]
        before = {p: (p.read_bytes(), p.stat().st_mtime_ns) for p in files}
        app = self.snapshot_app()
        self.adapter.sync()
        self.assertEqual(before, {p: (p.read_bytes(), p.stat().st_mtime_ns) for p in files})
        self.assertEqual(app, self.snapshot_app())
        (self.adapter.USER / "settings.json").write_text('{"editor.fontSize":16}')
        self.adapter.sync()
        self.assertEqual(json5.loads(settings.read_text()), {"editor.fontSize": 16})

    def test_copy_once_retains_unrelated_extensions_and_settings(self):
        (self.shared / "settings.jsonc").write_text('{"editor.fontSize":18}')
        self.adapter.PRIVATE.parent.mkdir()
        self.adapter.PRIVATE.write_text('{"company.setting":"private"}')
        (self.shared / "extensions.txt").write_text("new.extension\n")
        self.adapter.EXTENSIONS.write_text('[{"identifier":{"id":"existing.extension"}}]')
        local_bindings = self.state / "vscode/keybindings.local.json"
        local_bindings.parent.mkdir(parents=True)
        local_bindings.write_text(
            '[{"key":"ctrl+k","command":"local.command","args":"${vscodeDir}"}]'
        )

        def installed(*args, **kwargs):
            self.assertEqual(args[0][-2:], ["--install-extension", "new.extension"])
            self.adapter.EXTENSIONS.write_text(
                json.dumps(
                    [
                        {"identifier": {"id": "existing.extension"}},
                        {"identifier": {"id": "new.extension"}},
                    ]
                )
            )

        with patch("src.apps.vscode.subprocess.run", side_effect=installed) as run:
            self.adapter.install()
            self.assertEqual(run.call_count, 1)
        actual = json.loads((self.adapter.USER / "settings.json").read_text())
        self.assertEqual(actual["company.setting"], "private")
        self.assertEqual(actual["editor.fontSize"], 18)
        self.assertEqual(
            json.loads((self.adapter.USER / "keybindings.json").read_text())[0]["args"],
            self.shared.as_uri(),
        )
        (self.adapter.USER / "settings.json").write_text('{"editor.fontSize":22}')
        (self.shared / "settings.jsonc").write_text('{"editor.fontSize":10}')
        before = self.snapshot_app()
        with patch("src.apps.vscode.subprocess.run") as run:
            self.adapter.install()
            run.assert_not_called()
        self.assertEqual(before, self.snapshot_app())

    def test_legacy_baseline_does_not_skip_first_copy_without_marker(self):
        legacy = self.state / "vscode/extensions.json"
        legacy.parent.mkdir(parents=True)
        legacy.write_text("[]")
        before = self.snapshot_app()
        with patch.object(self.adapter, "copy_settings") as copy:
            self.adapter.install()
            copy.assert_called_once_with()
        self.assertEqual(before, self.snapshot_app())
        self.assertTrue((self.state / "vscode/installed").exists())

    def test_failed_first_copy_is_retryable(self):
        with (
            patch.object(self.adapter, "copy_settings", side_effect=RuntimeError("failed")),
            self.assertRaises(RuntimeError),
        ):
            self.adapter.install()
        self.assertFalse((self.state / "vscode/installed").exists())
        with patch.object(self.adapter, "copy_settings") as copy:
            self.adapter.install()
            copy.assert_called_once()

    def test_watches_inputs_and_presets(self):
        self.assertIn(self.adapter.USER, self.adapter.WATCH_PATHS)
        self.assertIn(self.adapter.EXTENSIONS, self.adapter.WATCH_PATHS)
        self.assertIn(self.shared, self.adapter.WATCH_PATHS)
        self.assertIn(self.adapter.PRIVATE, self.adapter.WATCH_PATHS)

    def test_yaml_copying_is_independent_of_disabled_daemon(self):
        (self.shared / "settings.jsonc").write_text('{"editor.fontSize":18}')
        apps.sync_apps(self.setup, "install")
        self.assertEqual(
            json.loads((self.adapter.USER / "settings.json").read_text())["editor.fontSize"], 18
        )
        self.assertTrue((self.state / "vscode/installed").exists())

    def test_late_private_clone_blocks_every_output_until_reconciled(self):
        self.adapter.install()
        self.adapter.sync()
        before = {p: p.read_bytes() for p in self.shared.iterdir()}
        self.adapter.PRIVATE.parent.mkdir()
        self.adapter.PRIVATE.write_text('{"company.feature": true}')
        self.adapter.EXTENSIONS.write_text('[{"identifier":{"id":"fixture.extension"}}]')
        with self.assertRaisesRegex(RuntimeError, "preset changed"):
            self.adapter.sync()
        self.assertEqual(before, {p: p.read_bytes() for p in self.shared.iterdir()})
        self.assertEqual(json.loads(self.adapter.PRIVATE.read_text()), {"company.feature": True})
        self.assertIn("company.feature", json.loads(self.adapter.key_file.read_text()))
        (self.adapter.USER / "settings.json").write_text('{"company.feature": true}')
        self.adapter.sync()
        self.assertIn("fixture.extension", (self.shared / "extensions.txt").read_text())
        self.assertNotIn("company.feature", (self.shared / "settings.jsonc").read_text())

    def test_incoming_shortcuts_block_export_until_native_sync_catches_up(self):
        self.adapter.sync()
        target = self.shared / "keybindings.json"
        target.write_text('[{"key":"ctrl+x","command":"example"}]')
        (self.adapter.USER / "settings.json").write_text('{"editor.fontSize":16}')
        with self.assertRaisesRegex(RuntimeError, "preset changed"):
            self.adapter.sync()
        self.assertEqual(json5.loads((self.shared / "settings.jsonc").read_text()), {})
        (self.adapter.USER / "keybindings.json").write_text(target.read_text())
        self.adapter.sync()
        self.assertEqual(
            json5.loads((self.shared / "settings.jsonc").read_text()), {"editor.fontSize": 16}
        )

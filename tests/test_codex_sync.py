"""Codex sync preserves local state and fails safely."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import tomlkit

from src.apps.codex import Codex
from src.config import Setup, load_setup


def adapter_for(root, settings):
    return Codex(Setup(root, {"codex": settings}, {"state": "state"}, (), ()))


class CodexSyncTests(unittest.TestCase):
    def mcp_adapter(self, root, shared, local, baseline=None):
        settings = {
            **load_setup().settings["codex"],
            "private": str(root / "private.toml"),
            "shared": str(root / "shared.toml"),
            "destination": str(root / "local.toml"),
            "baseline": str(root / "baseline.toml"),
            "backups": str(root / "backups"),
        }
        for key, data in (("shared", shared), ("destination", local), ("baseline", baseline)):
            if data is not None:
                Path(settings[key]).write_text(tomlkit.dumps(data))
        return adapter_for(root, settings)

    def test_missing_target_privacy_rules_prevent_export(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            adapter = self.mcp_adapter(root, {}, {"notify": ["local"]})
            del adapter.CONFIG["local_only"]
            with self.assertRaisesRegex(ValueError, "setup-codex.*local_only"):
                adapter.sync()
            self.assertEqual(adapter.SHARED.read_text(), "")

    def test_workspace_default_expands_at_install_and_stays_local(self):
        for platform in ("darwin", "linux"):
            with self.subTest(platform=platform), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                adapter = self.mcp_adapter(root, {"model": "preset"}, {})
                with patch("sys.platform", platform), patch.object(Path, "home", return_value=root):
                    adapter.install()
                    adapter.sync()
                local = tomlkit.parse((root / "local.toml").read_text())
                workspace = local.get("desktop", {}).get("projectlessWorkspaceRoot")
                expected = root / "dev/Codex"
                self.assertEqual(workspace, str(expected) if platform == "darwin" else None)
                self.assertEqual(expected.exists(), platform == "darwin")
                self.assertNotIn("projectlessWorkspaceRoot", adapter.SHARED.read_text())

    def test_incoming_url_change_requires_local_auth_review(self):
        for auth, value in (
            ("http_headers", {"Authorization": "fixture"}),
            ("http_headers_helper", "/fixture/helper"),
            ("bearer_token", "fixture"),
            ("bearer_token_env_var", "FIXTURE"),
            ("env_http_headers", {"Authorization": "FIXTURE"}),
        ):
            with self.subTest(auth=auth), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                server = {"url": "https://old.invalid", auth: value}
                adapter = self.mcp_adapter(root, {}, {"mcp_servers": {"docs": server}})
                adapter.sync()
                self.assertNotIn(auth, adapter.SHARED.read_text())
                changed = adapter.SHARED.read_text().replace("old.invalid", "new.invalid")
                adapter.SHARED.write_text(changed)
                before = {p: p.read_bytes() for p in root.glob("*.toml")}
                with self.assertRaisesRegex(ValueError, "mcp_servers.docs.url"):
                    adapter.sync()
                self.assertEqual(before, {p: p.read_bytes() for p in root.glob("*.toml")})
                local = root / "local.toml"
                local.write_text(local.read_text().replace("old.invalid", "new.invalid"))
                adapter.sync()
                self.assertIn(auth, local.read_text())

    def test_copy_only_preserves_both_presets_and_private_guard_until_sync(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            local = {"model": "mine", "desktop": {"projectlessWorkspaceRoot": "/fixture"}}
            adapter = self.mcp_adapter(root, {"model": "preset"}, local)
            private = '[mcp_servers.work]\nurl="https://work.invalid"\n'
            adapter.PRIVATE.write_text(private)
            before = adapter.SHARED.read_bytes()
            adapter.install()
            self.assertEqual(before, adapter.SHARED.read_bytes())
            self.assertEqual(private, adapter.PRIVATE.read_text())
            self.assertIn("work.invalid", (root / "local.toml").read_text())
            adapter.PRIVATE.unlink()
            with self.assertRaisesRegex(FileNotFoundError, "private MCP"):
                adapter.sync()
            self.assertEqual(before, adapter.SHARED.read_bytes())
            adapter.PRIVATE.write_text(private)
            adapter.sync()
            self.assertEqual(tomlkit.parse(adapter.SHARED.read_text()), {"model": "mine"})
            self.assertEqual(
                tomlkit.parse((root / "local.toml").read_text())["desktop"][
                    "projectlessWorkspaceRoot"
                ],
                "/fixture",
            )

    def test_copy_public_server_to_private_moves_it_and_preserves_local_auth(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            server = {"url": "https://work.invalid", "http_headers_helper": "/local/auth"}
            local = {"mcp_servers": {"work": server}}
            adapter = self.mcp_adapter(root, {}, local)
            target = root / "local.toml"
            private = root / "private.toml"
            private.touch()
            adapter.sync()
            self.assertEqual(
                tomlkit.parse(adapter.SHARED.read_text()),
                {"mcp_servers": {"work": {"url": server["url"]}}},
            )
            private.write_bytes(adapter.SHARED.read_bytes())
            adapter.sync()
            self.assertEqual(tomlkit.parse(adapter.SHARED.read_text()), {})
            self.assertEqual(tomlkit.parse(target.read_text()), local)
            server["url"] = "https://changed.invalid"
            target.write_text(tomlkit.dumps(local))
            adapter.sync()
            self.assertEqual(
                tomlkit.parse(private.read_text()),
                {"mcp_servers": {"work": {"url": server["url"]}}},
            )
            self.assertEqual(tomlkit.parse(adapter.SHARED.read_text()), {})
            private.unlink()
            with self.assertRaises(FileNotFoundError):
                adapter.sync()
            self.assertEqual(tomlkit.parse(target.read_text()), local)
            self.assertEqual(tomlkit.parse(adapter.SHARED.read_text()), {})

    def test_private_deletion_conflicting_with_local_tool_edit_stops_before_export(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            adapter = self.mcp_adapter(root, {}, {})
            private = root / "private.toml"
            private.write_text('[mcp_servers.work]\nurl="https://work.invalid"\n')
            adapter.sync()
            target = root / "local.toml"
            target.write_text(
                target.read_text() + "\n[mcp_servers.work.tools.internal]\nenabled=true\n"
            )
            private.write_text("")
            before = {p: p.read_bytes() for p in root.glob("*.toml")}
            with self.assertRaisesRegex(ValueError, "Conflicting Codex setting: mcp_servers.work"):
                adapter.sync()
            self.assertEqual(before, {p: p.read_bytes() for p in root.glob("*.toml")})

    def test_private_adoption_preserves_presets_and_syncs_deletions(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            server = {"url": "https://work.invalid"}
            public = {"mcp_servers": {"new": {"url": "https://public.invalid"}}}
            adapter = self.mcp_adapter(root, {}, public)
            private = root / "private.toml"
            private.write_text(tomlkit.dumps({"mcp_servers": {"preset": server}}))
            adapter.adopt_settings()
            self.assertEqual(tomlkit.parse(adapter.SHARED.read_text()), public)
            adapter.sync()
            target = root / "local.toml"
            self.assertEqual(
                set(tomlkit.parse(target.read_text())["mcp_servers"]), {"new", "preset"}
            )
            target.write_text(tomlkit.dumps(public))
            adapter.sync()
            self.assertEqual(tomlkit.parse(private.read_text()), {})
            self.assertEqual(tomlkit.parse(adapter.SHARED.read_text()), public)

    def test_mcp_export_keeps_stdio_local_and_shares_http_without_auth(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            stdio = {
                "command": "npx",
                "args": ["-y", "local-tools"],
                "env": {"TOKEN": "synthetic-private"},
                "env_vars": ["LOCAL_PIPE"],
                "startup_timeout_sec": 90,
            }
            http = {
                "url": "https://example.invalid/mcp",
                "startup_timeout_sec": 20,
                "http_headers": {"Authorization": "synthetic-private"},
                "http_headers_helper": "/machine/auth-helper",
                "bearer_token": "synthetic-private",
            }
            adapter = self.mcp_adapter(root, {}, {"mcp_servers": {"tools": stdio, "docs": http}})
            before = (root / "local.toml").read_bytes()
            adapter.adopt_settings()
            self.assertEqual((root / "local.toml").read_bytes(), before)
            adapter.sync()
            self.assertEqual(
                tomlkit.parse((root / "local.toml").read_text())["mcp_servers"],
                {"tools": stdio, "docs": http},
            )
            self.assertEqual(
                tomlkit.parse((root / "shared.toml").read_text())["mcp_servers"],
                {"docs": {"url": http["url"], "startup_timeout_sec": 20}},
            )
            exported = (root / "shared.toml").read_bytes()
            data = tomlkit.parse((root / "local.toml").read_text())
            data["mcp_servers"]["tools"]["args"].append("--local-option")
            (root / "local.toml").write_text(tomlkit.dumps(data))
            adapter.sync()
            self.assertEqual((root / "shared.toml").read_bytes(), exported)
            self.assertIn("--local-option", (root / "local.toml").read_text())

    def test_install_drops_shared_stdio_and_fragments_without_changing_local_launcher(self):
        source = Path(__file__).resolve().parents[1] / "config/codex/config.toml"
        for existing in (False, True):
            with self.subTest(existing=existing), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                shared = tomlkit.parse(source.read_text())
                stdio = {
                    "command": "/machine/helper",
                    "args": ["--private"],
                    "startup_timeout_sec": 90,
                }
                shared["mcp_servers"]["obsolete_metadata"] = {"startup_timeout_sec": 120}
                shared["mcp_servers"]["another_machine"] = stdio
                local = {"mcp_servers": {"local_tools": stdio}} if existing else None
                adapter = self.mcp_adapter(root, shared, local)
                adapter.install()
                adapter.sync()
                exported = tomlkit.parse((root / "shared.toml").read_text())["mcp_servers"]
                installed = tomlkit.parse((root / "local.toml").read_text())["mcp_servers"]
                self.assertEqual(set(exported), {"openaiDeveloperDocs"})
                self.assertEqual(
                    set(installed),
                    {"openaiDeveloperDocs", "local_tools"} if existing else {"openaiDeveloperDocs"},
                )
                if existing:
                    self.assertEqual(installed["local_tools"], stdio)

    def test_http_server_with_local_url_stays_local_as_a_complete_definition(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            server = {"url": "https://private.example.invalid/mcp", "startup_timeout_sec": 90}
            adapter = self.mcp_adapter(root, {}, {"mcp_servers": {"private_docs": server}})
            adapter.CONFIG["local_only"].append(["mcp_servers", "*", "url"])
            adapter.sync()
            self.assertNotIn("mcp_servers", tomlkit.parse((root / "shared.toml").read_text()))
            self.assertEqual(
                tomlkit.parse((root / "local.toml").read_text())["mcp_servers"]["private_docs"],
                server,
            )

    def test_http_deletion_removes_its_auth_fragment_with_backup_and_keeps_stdio(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            http = {"url": "https://example.invalid/mcp"}
            stdio = {"command": "local-helper"}
            adapter = self.mcp_adapter(
                root,
                {"mcp_servers": {"docs": http}},
                {
                    "mcp_servers": {
                        "docs": {**http, "http_headers": {"Authorization": "synthetic-private"}},
                        "tools": stdio,
                    }
                },
            )
            adapter.sync()
            original = (root / "local.toml").read_bytes()
            (root / "shared.toml").write_text("")
            adapter.sync()
            self.assertEqual(
                tomlkit.parse((root / "local.toml").read_text())["mcp_servers"], {"tools": stdio}
            )
            self.assertTrue(any(p.read_bytes() == original for p in (root / "backups").iterdir()))
            adapter.sync()
            self.assertNotIn("mcp_servers", tomlkit.parse((root / "shared.toml").read_text()))

    def test_http_server_cannot_replace_local_stdio_server_of_same_name(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            adapter = self.mcp_adapter(
                root,
                {"mcp_servers": {"tools": {"url": "https://example.invalid/mcp"}}},
                {"mcp_servers": {"tools": {"command": "local-helper"}}},
            )
            before = {p: p.read_bytes() for p in root.iterdir()}
            with self.assertRaisesRegex(ValueError, "local configuration: mcp_servers.tools"):
                adapter.sync()
            self.assertEqual(before, {p: p.read_bytes() for p in root.iterdir()})

    def test_equal_adoption_and_sync_preserve_shared_comments_and_formatting(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            shared, target = root / "shared.toml", root / "local.toml"
            shared.write_text('# Keep this comment\nmodel = "fixture"\n')
            target.write_text('model="fixture"\n[projects.local]\ntrust_level="trusted"\n')
            settings = {
                "shared": str(shared),
                "private": str(root / "private.toml"),
                "destination": str(target),
                "baseline": str(root / "baseline"),
                "backups": str(root / "backups"),
                "local_only": [["projects"]],
            }
            adapter = adapter_for(root, settings)
            before = (shared.read_bytes(), shared.stat().st_mtime_ns)
            adapter.adopt_settings()
            adapter.sync()
            self.assertEqual(before, (shared.read_bytes(), shared.stat().st_mtime_ns))
            self.assertFalse((root / "backups").exists())
            target.write_text('model="changed"\n[projects.local]\ntrust_level="trusted"\n')
            adapter.sync()
            self.assertEqual(tomlkit.parse(shared.read_text())["model"], "changed")
            self.assertNotIn("projects", tomlkit.parse(shared.read_text()))

    def test_merge_preserves_local_state_and_rerun_is_unchanged(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            shared = root / "shared.toml"
            target = root / "local.toml"
            backups = root / "backups"
            shared.write_text('model="new"\n[desktop]\ntheme="dark"\n')
            target.write_text(
                '# private comment\nmodel="old"\nnotify=["/local/script"]\n'
                '[desktop]\ntheme="light"\nlocal_path="/private"\n'
                '[projects."/private/project"]\ntrust_level="trusted"\n'
            )
            settings = {
                "shared": str(shared),
                "private": str(root / "private.toml"),
                "destination": str(target),
                "baseline": str(root / "baseline"),
                "local_only": [["projects"], ["notify"], ["desktop", "local_path"]],
                "backups": str(backups),
            }
            adapter = adapter_for(root, settings)
            adapter.sync()
            data = tomlkit.parse(target.read_text())
            self.assertEqual(data["model"], "old")
            self.assertEqual(data["desktop"]["local_path"], "/private")
            self.assertIn("/private/project", data["projects"])
            self.assertIn("# private comment", target.read_text())
            self.assertTrue(backups.exists())
            before = target.stat().st_mtime_ns
            adapter.sync()
            self.assertEqual(target.stat().st_mtime_ns, before)
            self.assertGreaterEqual(len(list(backups.iterdir())), 1)
            self.assertNotIn("/private", shared.read_text())
            self.assertEqual(target.stat().st_mode & 0o777, 0o600)

    def test_install_copies_missing_presets_once_without_daemon_sync(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            shared, target = root / "shared.toml", root / "local.toml"
            shared.write_text('model="preset"\n')
            target.write_text('[projects."/private/project"]\ntrust_level="trusted"\n')
            settings = {
                "shared": str(shared),
                "private": str(root / "private.toml"),
                "destination": str(target),
                "backups": str(root / "backups"),
                "baseline": str(root / "baseline"),
                "local_only": [["projects"]],
            }
            adapter = adapter_for(root, settings)
            adapter.install()
            result = tomlkit.parse(target.read_text())
            self.assertEqual(result["model"], "preset")
            self.assertIn("/private/project", result["projects"])
            self.assertNotIn("/private/project", shared.read_text())
            before = target.read_bytes()
            shared.write_text('model="changed"\n')
            adapter.install()
            self.assertEqual(target.read_bytes(), before)

    def test_invalid_or_conflicting_input_leaves_local_file_untouched(self):
        for shared_text, local_text in [
            ("broken = [", 'model="local"'),
            ('model="shared"', "broken = ["),
        ]:
            with self.subTest(shared=shared_text), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                shared, target = root / "shared", root / "local"
                shared.write_text(shared_text)
                target.write_text(local_text)
                adapter = adapter_for(
                    root,
                    {
                        "shared": str(shared),
                        "private": str(root / "private.toml"),
                        "destination": str(target),
                        "backups": str(root / "backups"),
                        "baseline": str(root / "baseline"),
                        "local_only": [],
                    },
                )
                with self.assertRaises(ValueError):
                    adapter.sync()
                self.assertEqual(target.read_text(), local_text)
                self.assertFalse((root / "backups").exists())

    def test_new_keys_deletions_and_conflicts(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            shared, target = root / "shared", root / "local"
            shared.write_text('model="a"\n')
            target.write_text('model="b"\n')
            adapter = adapter_for(
                root,
                {
                    "shared": str(shared),
                    "private": str(root / "private.toml"),
                    "destination": str(target),
                    "backups": str(root / "backups"),
                    "baseline": str(root / "base"),
                    "local_only": [["projects"], ["mcp_servers", "*", "env"]],
                },
            )
            adapter.sync()
            target.write_text(
                target.read_text()
                + 'new_feature=true\n[mcp_servers.test]\ncommand="/private/helper"\n[mcp_servers.test.env]\nTOKEN="private"\n'
            )
            adapter.sync()
            self.assertTrue(tomlkit.parse(shared.read_text())["new_feature"])
            self.assertNotIn("private", shared.read_text())
            shared.write_text('model="b"\n')
            adapter.sync()
            self.assertNotIn("new_feature", tomlkit.parse(target.read_text()))
            self.assertIn("private", target.read_text())
            target.write_text(target.read_text().replace('model="b"', 'model="local"'))
            shared.write_text('model="repo"\n')
            before = [p.read_bytes() for p in (target, shared, root / "base")]
            with self.assertRaisesRegex(ValueError, "Conflicting"):
                adapter.sync()
            self.assertEqual(before, [p.read_bytes() for p in (target, shared, root / "base")])

    def test_table_replacement_cannot_erase_excluded_fields(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            shared, target = root / "shared", root / "local"
            shared.write_text("")
            target.write_text('[desktop]\nprivate="keep"\n')
            adapter = adapter_for(
                root,
                {
                    "shared": str(shared),
                    "private": str(root / "private.toml"),
                    "destination": str(target),
                    "backups": str(root / "backups"),
                    "baseline": str(root / "base"),
                    "local_only": [["desktop", "private"]],
                },
            )
            adapter.sync()
            shared.write_text('desktop="replacement"\n')
            before = target.read_bytes()
            with self.assertRaisesRegex(ValueError, "local fields"):
                adapter.sync()
            self.assertEqual(target.read_bytes(), before)

    def test_missing_file_after_baseline_stops_without_writes(self):
        for missing in ("local", "shared", "both"):
            with self.subTest(missing=missing), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                files = {name: root / name for name in ("local", "shared", "baseline")}
                for file in files.values():
                    file.write_text('model="synthetic"\n')
                for name in ("local", "shared") if missing == "both" else (missing,):
                    files[name].unlink()
                settings = {
                    "shared": str(files["shared"]),
                    "private": str(root / "private.toml"),
                    "destination": str(files["local"]),
                    "baseline": str(files["baseline"]),
                    "backups": str(root / "backups"),
                    "local_only": [],
                }
                before = {p.name: p.read_bytes() for p in root.iterdir()}
                adapter = adapter_for(root, settings)
                with self.assertRaisesRegex(FileNotFoundError, "restore missing configuration"):
                    adapter.sync()
                self.assertEqual(before, {p.name: p.read_bytes() for p in root.iterdir()})

    def test_first_run_initializes_missing_files(self):
        for missing in ("local", "shared", "both"):
            with self.subTest(missing=missing), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                for name in ("local", "shared"):
                    if missing not in (name, "both"):
                        (root / name).write_text('model="synthetic"\n')
                adapter = adapter_for(
                    root,
                    {
                        "shared": str(root / "shared"),
                        "private": str(root / "private.toml"),
                        "destination": str(root / "local"),
                        "baseline": str(root / "baseline"),
                        "backups": str(root / "backups"),
                        "local_only": [],
                    },
                )
                adapter.sync()
                expected = {} if missing == "both" else {"model": "synthetic"}
                for name in ("local", "shared", "baseline"):
                    self.assertEqual(tomlkit.parse((root / name).read_text()), expected)

    def test_existing_empty_file_still_intentionally_removes_all_portable_keys(self):
        for empty in ("local", "shared"):
            with self.subTest(empty=empty), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                for name in ("local", "shared", "baseline"):
                    (root / name).write_text('model="synthetic"\n')
                (root / empty).write_text("")
                adapter = adapter_for(
                    root,
                    {
                        "shared": str(root / "shared"),
                        "private": str(root / "private.toml"),
                        "destination": str(root / "local"),
                        "baseline": str(root / "baseline"),
                        "backups": str(root / "backups"),
                        "local_only": [],
                    },
                )
                adapter.sync()
                for name in ("local", "shared", "baseline"):
                    self.assertEqual(tomlkit.parse((root / name).read_text()), {})

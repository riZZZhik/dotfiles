"""Exercise Linux selection and file lifecycle without changing the real home."""

import shutil
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from src import apps, cli, config, linux
from src import detach as operation

ROOT = Path(__file__).resolve().parents[1]


class LinuxTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.base = Path(temporary.name)
        self.home = self.base / "user"
        self.home.mkdir()
        platform = patch("sys.platform", "linux")
        platform.start()
        self.addCleanup(platform.stop)

    def test_linux_selection_has_cli_packages_and_no_desktop_settings(self):
        setup = config.load_setup(ROOT)
        self.assertEqual(setup.copies, ("home", "codex"))
        self.assertEqual(setup.apps, ("codex",))
        packages = setup.packages
        self.assertIn("glab", packages["apt"])
        with (
            patch.object(linux.platform, "freedesktop_os_release", return_value={"ID": "ubuntu"}),
            patch.object(linux, "privileged") as apt,
            patch.object(linux, "install_release") as release,
            patch.object(Path, "home", return_value=self.home),
            patch.object(linux.shutil, "which", return_value=None),
        ):
            with patch.object(apps, "sync_apps"):
                cli.apply(replace(setup, copies=()), "install")
            apt.assert_called_once_with("apt-get", "install", "-y", *packages["apt"])
            self.assertEqual(
                [x.args[0] for x in release.call_args_list],
                packages["release"],
            )

    def test_bad_ubuntu_selection_fails_before_apt(self):
        with (
            patch.object(linux.platform, "freedesktop_os_release", return_value={"ID": "ubuntu"}),
            patch.object(linux, "privileged") as run,
        ):
            with self.assertRaises(ValueError):
                linux.install_packages(["git"], ["unknown"])
            run.assert_not_called()

    def test_apply_preserves_existing_files_and_skips_mac_home_and_daemon(self):
        root = self.base / "repo"
        (root / "config/codex").mkdir(parents=True)
        shutil.copy2(ROOT / "config/setup.yaml", root / "config/setup.yaml")
        (root / "config/codex/AGENTS.md").write_text("# fixture\n")
        (root / "home").mkdir()
        (root / "home/.zshrc").write_text("# fixture shell\n")
        original = self.home / ".zshrc"
        original.write_text("original shell\n")
        with (
            patch.object(Path, "home", return_value=self.home),
            patch.object(apps, "sync_apps"),
            patch.object(cli, "run_shell"),
            patch.object(linux, "set_zsh_default") as default_shell,
        ):
            cli.apply(config.load_setup(root))
            backups = list((root / ".private/backups/links").glob("*/.zshrc"))
            self.assertEqual([p.read_text() for p in backups], ["original shell\n"])
            self.assertTrue(original.is_symlink())
            self.assertFalse((self.home / ".config/karabiner").exists())
            self.assertFalse((self.home / ".config/linearmouse").exists())
            cli.apply(config.load_setup(root))
            self.assertEqual(backups, list((root / ".private/backups/links").glob("*/.zshrc")))
        self.assertTrue(default_shell.called)
        with patch.object(apps.subprocess, "run") as run:
            apps.install_agent(config.load_setup(ROOT))
        run.assert_not_called()

    def test_disabling_home_presets_preserves_the_login_shell(self):
        with (
            patch.object(apps, "sync_apps"),
            patch.object(linux, "set_zsh_default") as default_shell,
        ):
            cli.apply(replace(config.load_setup(ROOT), copies=()))
        default_shell.assert_not_called()

    def test_explicit_private_file_destination_and_home_escape(self):
        source = self.base / "private/key"
        source.parent.mkdir()
        source.write_text("synthetic\n")
        with patch.object(Path, "home", return_value=self.home):
            cli.main(["link", str(source), ".ssh/id_example"])
            self.assertEqual((self.home / ".ssh/id_example").resolve(), source.resolve())
            for destination in ["../outside", "/tmp/outside"]:
                with self.assertRaises(SystemExit):
                    cli.main(["link", str(source), destination])
            (self.home / "escape").symlink_to(self.base)
            with self.assertRaises(SystemExit):
                cli.main(["link", str(source), "escape/key"])

    def test_detach_materializes_owned_private_links_without_launchctl(self):
        public, private = self.base / "public", self.home / ".dotfiles_secret"
        (public / "home").mkdir(parents=True)
        overlay = private / "generated"
        overlay.mkdir(parents=True)
        (overlay / ".gitconfig-platform").write_text("# local helper\n")
        target = self.home / ".gitconfig-platform"
        target.symlink_to(overlay / target.name)
        with (
            patch.object(Path, "home", return_value=self.home),
            patch.object(apps.subprocess, "run") as run,
        ):
            setup = replace(config.load_setup(ROOT), root=public)
            operation.detach(setup)
            operation.detach(setup)
        run.assert_not_called()
        self.assertFalse(target.is_symlink())
        self.assertEqual(target.read_text(), "# local helper\n")

    def test_managed_release_is_preserved_without_network_or_commands(self):
        destination = self.home / ".local/bin/fzf"
        destination.parent.mkdir(parents=True)
        destination.write_text("installed executable\n")
        state = self.home / ".local/state/dotfiles/packages/fzf.json"
        state.parent.mkdir(parents=True)
        state.write_text('{"version":"v1.0"}\n')
        with (
            patch.object(Path, "home", return_value=self.home),
            patch.object(linux, "download") as download,
            patch.object(linux.subprocess, "run") as run,
        ):
            linux.install_release("fzf")
        download.assert_not_called()
        run.assert_not_called()
        self.assertEqual(destination.read_text(), "installed executable\n")
        self.assertEqual(state.read_text(), '{"version":"v1.0"}\n')

    def test_release_failure_preserves_installed_executable(self):
        destination = self.home / ".local/bin/fzf"
        destination.parent.mkdir(parents=True)
        destination.write_text("original executable\n")

        def download(url, target):
            if target.name == "release.json":
                target.write_text(
                    '{"tag_name":"v1.0","assets":[{"name":"fzf-1.0-linux_arm64.tar.gz","browser_download_url":"https://example.invalid/archive","digest":"sha256:wrong"}]}'
                )
            else:
                target.write_bytes(b"invalid archive")

        with (
            patch.object(Path, "home", return_value=self.home),
            patch.object(linux.platform, "machine", return_value="aarch64"),
            patch.object(linux, "download", side_effect=download),
            self.assertRaisesRegex(RuntimeError, "Checksum mismatch"),
        ):
            linux.install_release("fzf")
        self.assertEqual(destination.read_text(), "original executable\n")


if __name__ == "__main__":
    unittest.main()

import os
import plistlib
import shutil
import subprocess
import sys
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import yaml

from src import apps
from src import cli as installer
from src import config as model
from src.apps.base import write_if_changed

SOURCE = Path(__file__).resolve().parents[1]
main = installer.main
configuration = installer


class InstallerTests(unittest.TestCase):
    def setUp(self):
        platform_patch = patch("sys.platform", "darwin")
        platform_patch.start()
        self.addCleanup(platform_patch.stop)
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name) / "repo with spaces"
        self.root.mkdir(parents=True)
        (self.root / "config").mkdir()
        shutil.copy2(SOURCE / "config/setup.yaml", self.root / "config/setup.yaml")
        (self.root / "home/.config").mkdir(parents=True)
        (self.root / "home/.zshrc").write_text("# fixture shell\n")
        (self.root / "home/.config/starship.toml").write_text("# fixture prompt\n")
        self.setup = model.load_setup(self.root)
        (self.root / "config/codex").mkdir()
        for name in model.CODEX_LINKS:
            (self.root / "config/codex" / name).write_text("original")
        self.local_home = Path(self.temp.name) / "local-home"
        self.local_home.mkdir()
        home_patch = patch.object(configuration.Path, "home", return_value=self.local_home)
        home_patch.start()
        self.addCleanup(home_patch.stop)
        fork = patch("src.cli.run_shell")
        fork.start()
        self.addCleanup(fork.stop)
        self.shell_command("uname", "echo Darwin\n")
        self.shell_command("launchctl", "exit 113\n")

    def init_git(self, *, commit=False):
        self.git("init", "-q")
        if commit:
            self.git("config", "user.name", "Fixture")
            self.git("config", "user.email", "fixture@example.test")
            self.git("add", ".")
            self.git("-c", "commit.gpgsign=false", "commit", "-qm", "fixture")

    def copy_runtime(self):
        # Both the launcher and its Python subprocess must see the simulated OS.
        (self.root / "sitecustomize.py").write_text("import sys; sys.platform='darwin'\n")
        sheldon = self.local_home / ".local/bin/sheldon"
        sheldon.parent.mkdir(parents=True, exist_ok=True)
        sheldon.write_text('#!/bin/bash\n[[ "$*" == lock ]]\n')
        sheldon.chmod(0o755)
        shutil.copytree(
            SOURCE / "src", self.root / "src", ignore=shutil.ignore_patterns("__pycache__")
        )

    def git(self, *args):
        return subprocess.check_output(["git", "-C", str(self.root), *args], text=True)

    def configure(self, *apps):
        path = self.root / "config/setup.yaml"
        document = yaml.safe_load(path.read_text())
        document["copy_settings"] = ["home", *apps]
        document["sync"]["apps"] = list(apps)
        path.write_text(yaml.safe_dump(document))

    def test_brewfile_installed_once_and_skipped_on_apply(self):
        manifests = []

        def capture(command, filename):
            self.assertEqual(command, "packages")
            manifests.append(Path(filename).read_text().splitlines())

        with patch.object(apps, "sync_apps"), patch.object(installer, "run_shell") as run:
            run.side_effect = capture
            setup = replace(self.setup, copies=())
            installer.apply(setup, "install")
            installer.apply(setup)
            run.assert_called_once()
            self.assertFalse(Path(run.call_args.args[1]).exists())
        for tool in ["git", "git-lfs", "gh", "glab", "mas"]:
            self.assertEqual(manifests[0].count(f"brew '{tool}'"), 1)
        self.assertIn("mas 'Keynote', id: 409183694", manifests[0])

    def test_selecting_package_groups_preserves_settings_and_sync(self):
        path = self.root / "config/setup.yaml"
        document = yaml.safe_load(path.read_text())
        for name in ("setup-codex", "setup-development", "setup-desktop"):
            document[name].pop("apps", None)
        path.write_text(yaml.safe_dump(document))
        setup = model.load_setup(self.root)
        self.assertEqual(setup.settings, self.setup.settings)
        self.assertEqual(setup.apps, self.setup.apps)
        self.assertEqual(setup.copies, self.setup.copies)
        self.assertIn("sheldon", setup.packages["brew"])
        self.assertEqual(
            setup.packages["cask"], ["iterm2", "font-fira-code", "font-fira-code-nerd-font"]
        )
        self.assertNotIn("duti", setup.packages["brew"])
        self.assertNotIn("mas", setup.packages)

    def test_commenting_out_the_last_package_keeps_other_platforms_and_settings(self):
        settings, packages = model.collect_targets(
            yaml.safe_load("""
            setup-terminal:
              apps:
                # brew: [zsh]
            setup-codex:
              apps:
                cask:
                  # - codex
                release: [codex]
              settings:
                codex: {projectless_workspace_root: ~/dev/Codex}
        """)
        )
        self.assertEqual(packages, {"release": ["codex"]})
        self.assertEqual(settings["codex"]["projectless_workspace_root"], "~/dev/Codex")

    def test_macos_commands_and_vscode_associations_have_separate_settings(self):
        settings = self.setup.settings["macos"]
        self.assertNotIn("editor", settings)
        self.assertIn("file_associations", self.setup.settings["vscode"])
        with patch.object(configuration.subprocess, "run") as run:
            configuration.macos_preferences(settings)
        commands = [call.args[0] for call in run.call_args_list if call.args[0][0] == "defaults"]
        self.assertEqual(len(commands), 19)
        self.assertIn(
            ["defaults", "-currentHost", "write", "com.apple.controlcenter", "Sound", "-int", "18"],
            commands,
        )
        self.assertNotIn("duti", {call.args[0][0] for call in run.call_args_list})
        settings["defaults"] = ['defaults write test greeting "hello world"']
        with (
            patch.object(configuration.subprocess, "run") as run,
        ):
            configuration.macos_preferences(settings)
        self.assertIn(
            ["defaults", "write", "test", "greeting", "hello world"],
            [call.args[0] for call in run.call_args_list],
        )

    def test_vscode_associations_do_not_require_macos_presets(self):
        self.shell_command("duti", 'echo "$*" >> "$COMMAND_LOG"\n')
        log = Path(self.temp.name) / "associations.log"
        with (
            patch.object(apps, "sync_apps"),
            patch.dict(
                os.environ,
                {
                    "PATH": str(Path(self.temp.name) / "commands")
                    + os.pathsep
                    + os.environ["PATH"],
                    "COMMAND_LOG": str(log),
                },
            ),
        ):
            configuration.apply(replace(self.setup, copies=("vscode",)), command="install")
        self.assertEqual(
            log.read_text().splitlines(),
            [
                f"-s com.microsoft.VSCode {file_type} all"
                for file_type in (
                    "public.plain-text",
                    "public.source-code",
                    "public.shell-script",
                    "public.json",
                    "public.yaml",
                    "net.daringfireball.markdown",
                    "public.python-script",
                    "com.netscape.javascript-source",
                )
            ],
        )

    def test_invalid_targets_are_rejected(self):
        path = self.root / "config/setup.yaml"
        data = yaml.safe_load(path.read_text())
        for target in (
            {"mystery": True},
            {"apps": {"apt": "git"}},
            {"apps": {"apt": ["--help"]}},
            {"apps": {"mas": {"Pages": True}}},
            {"settings": {"codex": {}}},
        ):
            data["setup-test"] = target
            path.write_text(yaml.safe_dump(data))
            with self.subTest(target=target), self.assertRaisesRegex(ValueError, "setup-test"):
                model.load_setup(self.root)

    def test_daemon_selection_is_independent_of_preset_stages(self):
        path = self.root / "config/setup.yaml"
        document = yaml.safe_load(path.read_text())
        self.assertEqual(model.load_setup(self.root).apps, ("codex", "vscode", "iterm"))
        for invalid in (["unsupported"], ["vscode", "vscode"], "vscode"):
            document["sync"]["apps"] = invalid
            path.write_text(yaml.safe_dump(document))
            with self.assertRaises(ValueError):
                model.load_setup(self.root)

    def test_yaml_copy_selection_and_daemon_switch_are_validated(self):
        path = self.root / "config/setup.yaml"
        original = path.read_text()
        for invalid in (True, False, "vscode", ["unknown"], ["vscode", "vscode"], [False]):
            with self.subTest(invalid=invalid):
                document = yaml.safe_load(original)
                document["copy_settings"] = invalid
                path.write_text(yaml.safe_dump(document))
                with self.assertRaisesRegex(ValueError, "copy_settings"):
                    model.load_setup(self.root)
        document = yaml.safe_load(original)
        document["sync"]["enabled"] = "false"
        path.write_text(yaml.safe_dump(document))
        with self.assertRaisesRegex(ValueError, "must be true or false"):
            model.load_setup(self.root)

    def test_home_links_without_app_presets(self):
        with patch.object(apps, "sync_apps") as sync:
            configuration.apply(replace(self.setup, copies=("home",)))
        target = self.local_home / ".config/starship.toml"
        self.assertTrue(target.is_symlink())
        self.assertFalse(target.parent.is_symlink())
        self.assertEqual(target.resolve(), (self.root / "home/.config/starship.toml").resolve())
        extra = self.local_home / ".config/new-app.conf"
        extra.write_text("local only")
        self.assertFalse((self.root / "home/.config/new-app.conf").exists())
        sync.assert_called_once_with(replace(self.setup, copies=("home",)), "apply")

    def test_missing_home_source_stops_before_linking(self):
        shutil.rmtree(self.root / "home")
        with self.assertRaisesRegex(RuntimeError, "Restore the repository home/"):
            configuration.apply(replace(self.setup, copies=("home",)))
        self.assertEqual(list(self.local_home.iterdir()), [])

    def test_correct_directory_symlink_is_preserved_on_rerun(self):
        (self.local_home / ".config").symlink_to(self.root / "home/.config")
        source = self.root / "home/.config/personal.conf"
        source.write_text("personal")
        before = (self.local_home / ".config").lstat().st_mtime_ns
        configuration.link_home(self.root / "home", self.local_home, root=self.root)
        self.assertTrue((self.local_home / ".config").is_symlink())
        self.assertEqual((self.local_home / ".config/personal.conf").read_text(), "personal")
        self.assertEqual(source.read_text(), "personal")
        configuration.link_home(self.root / "home", self.local_home, root=self.root)
        self.assertFalse((self.root / ".private/backups/links").exists())
        self.assertEqual((self.local_home / ".config").lstat().st_mtime_ns, before)

    def test_link_replaces_symlinks_without_touching_targets_or_creating_backups(self):
        source = self.root / "home/.zshrc"
        other = self.local_home / "other"
        other.write_text("local target")
        destination = self.local_home / ".zshrc"
        for target in (other, self.local_home / "missing"):
            with self.subTest(target=target):
                destination.symlink_to(target)
                configuration.link(source, destination, root=self.root)
                self.assertEqual(destination.resolve(), source.resolve())
                before = destination.lstat().st_mtime_ns
                configuration.link(source, destination, root=self.root)
                self.assertEqual(destination.lstat().st_mtime_ns, before)
                destination.unlink()
        self.assertEqual(other.read_text(), "local target")
        self.assertFalse((self.root / ".private/backups").exists())

    def test_linking_a_file_to_itself_preserves_the_file_without_backup(self):
        source = self.local_home / ".zshrc"
        source.write_text("personal shell")
        main(["link", str(source), ".zshrc"], self.root)
        self.assertFalse(source.is_symlink())
        self.assertEqual(source.read_text(), "personal shell")
        self.assertFalse((self.root / ".private/backups").exists())

    def test_link_backs_up_a_directory_collision_inside_the_checkout(self):
        destination = self.local_home / ".zshrc"
        destination.mkdir()
        (destination / "personal").write_text("preserved")
        configuration.link(self.root / "home/.zshrc", destination, root=self.root)
        (backup,) = (self.root / ".private/backups/links").glob("*/.zshrc")
        self.assertEqual((backup / "personal").read_text(), "preserved")
        self.assertTrue(destination.is_symlink())

    def test_link_does_not_copy_a_directory_symlink_target_or_clean_unrelated_links(self):
        original = self.local_home / "external"
        original.mkdir()
        (original / "local-only").write_text("preserved")
        (self.local_home / ".config").symlink_to(original)
        unrelated = self.local_home / "unrelated"
        unrelated.symlink_to(self.root / "absent")
        main(["link", str(self.root / "home")], self.root)
        self.assertFalse((self.local_home / ".config/local-only").exists())
        self.assertEqual((original / "local-only").read_text(), "preserved")
        self.assertTrue(unrelated.is_symlink())

    def test_install_leaves_existing_index_untouched(self):
        self.init_git(commit=True)
        (self.root / "home/.zshrc").write_text("existing edit")
        self.git("add", "home/.zshrc")
        before = self.git("diff", "--cached")
        self.configure()
        with patch("builtins.input", side_effect=AssertionError("Unexpected prompt")):
            main(["install"], self.root)
        self.assertEqual(self.git("diff", "--cached"), before)

    def test_real_entrypoint_uses_edited_config_without_input(self):
        self.copy_runtime()
        self.configure()
        for name in ("install", ".python-version", "pyproject.toml"):
            shutil.copy2(SOURCE / name, self.root / name)
        self.shell_command("xcode-select", "exit 0\n")
        brew = self.local_home / ".local/bin/brew"
        brew.parent.mkdir(parents=True, exist_ok=True)
        brew.write_text(
            '#!/bin/bash\n[[ "$*" == cleanup ]] && exit 0\n'
            '[[ "$1 $2" == "bundle install" ]] && grep -q "visual-studio-code" "${3#--file=}"\n'
        )
        brew.chmod(0o755)
        self.shell_command(
            "uv",
            'case "$1" in\n'
            "  venv) mkdir -p .venv/bin; "
            'printf \'#!/bin/bash\\nexec "$INSTALLER_TEST_PYTHON" "$@"\\n\' '
            "> .venv/bin/python; chmod +x .venv/bin/python ;;\n"
            '  pip) [[ "$*" == *"--python .venv/bin/python --group installer"* ]] ;;\n'
            "  *) exit 91 ;;\n"
            "esac\n",
        )
        result = subprocess.run(
            ["bash", str(self.root / "install")],
            input="",
            text=True,
            capture_output=True,
            env={
                **os.environ,
                "HOME": str(self.local_home),
                "PYTHONPATH": str(self.root),
                "INSTALLER_TEST_PYTHON": sys.executable,
                "PATH": str(Path(self.temp.name) / "commands") + os.pathsep + os.environ["PATH"],
            },
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse((self.root / ".install/choices.local.json").exists())
        self.assertTrue((self.local_home / ".zshrc").is_symlink())

    def test_python_bootstrap_is_isolated_retryable_and_global_libraries_are_opt_in(self):
        self.copy_runtime()
        shutil.copy2(SOURCE / ".python-version", self.root / ".python-version")
        user_python = self.local_home / ".local/bin/python3"
        user_python.parent.mkdir(parents=True, exist_ok=True)
        user_python.write_text("existing user Python\n")
        self.shell_command("sudo", 'exec "$@"\n')
        self.shell_command("apt-get", "exit 0\n")
        self.shell_command(
            "uv",
            'printf "%s\\n" "$*" >> "$RUNTIME_LOG"\n'
            'case "$1" in\n'
            '  venv) mkdir -p .venv/bin; ln -sf "$INSTALLER_TEST_PYTHON" .venv/bin/python ;;\n'
            '  pip) if [[ "$*" == *"--group installer"* && "$RUNTIME_FAIL" == 1 ]]; '
            "then exit 89; fi ;;\n"
            '  python) [[ "$2" == install && "$*" == *--default* ]] ;;\n'
            "  *) exit 91 ;;\n"
            "esac\n",
        )
        log = Path(self.temp.name) / "runtime.log"
        env = {
            **os.environ,
            "HOME": str(self.local_home),
            "PATH": str(Path(self.temp.name) / "commands") + os.pathsep + os.environ["PATH"],
            "INSTALLER_TEST_PYTHON": sys.executable,
            "RUNTIME_LOG": str(log),
            "BASH_FUNC_source%%": "() { ID=ubuntu; }",
        }
        for platform, script in (("Darwin", "system.sh"), ("Linux", "linux.sh")):
            self.shell_command("uname", f"echo {platform}\n")
            for libraries in ([], ["fixture-library"]):
                with self.subTest(platform=platform, global_libraries=libraries):
                    (self.root / "pyproject.toml").write_text(
                        f"[dependency-groups]\ninstaller = []\nglobal = {libraries!r}\n"
                    )
                    log.unlink(missing_ok=True)
                    failed = subprocess.run(
                        ["bash", str(self.root / "src" / script), "--python"],
                        cwd=self.root,
                        check=False,
                        env={**env, "RUNTIME_FAIL": "1"},
                        capture_output=True,
                        text=True,
                    )
                    self.assertNotEqual(failed.returncode, 0)
                    self.assertNotIn("--group global", log.read_text())
                    log.unlink()
                    result = subprocess.run(
                        ["bash", str(self.root / "src" / script), "--python"],
                        cwd=self.root,
                        check=False,
                        env={**env, "RUNTIME_FAIL": "0"},
                        capture_output=True,
                        text=True,
                    )
                    self.assertEqual(result.returncode, 0, result.stderr)
                    commands = log.read_text().splitlines()
                    self.assertIn(
                        "pip install --python .venv/bin/python --group installer", commands
                    )
                    self.assertEqual(
                        any("--default" in command for command in commands), bool(libraries)
                    )
                    global_commands = [
                        command for command in commands if "--group global" in command
                    ]
                    self.assertEqual(
                        global_commands,
                        [
                            f"pip install --python {user_python} --break-system-packages --group global"
                        ]
                        if libraries
                        else [],
                    )
                    self.assertEqual(user_python.read_text(), "existing user Python\n")
                    self.assertTrue((self.root / ".venv/bin/python").is_file())

    def test_launcher_help_and_maintenance_do_not_bootstrap(self):
        self.copy_runtime()
        shutil.copy2(SOURCE / "install", self.root / "install")
        for name in ("uv", "brew", "xcode-select"):
            self.shell_command(name, "echo unexpected-setup >&2; exit 91\n")
        env = {
            **os.environ,
            "HOME": str(self.local_home),
            "PATH": str(Path(self.temp.name) / "commands") + os.pathsep + os.environ["PATH"],
        }
        for args in (["--help"], ["install", "--help"], ["link", "--help"]):
            with self.subTest(args=args):
                result = subprocess.run(
                    ["bash", str(self.root / "install"), *args],
                    check=False,
                    env=env,
                    text=True,
                    capture_output=True,
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn("Usage:", result.stdout)
        for command in ("apply", "sync", "link", "fork", "detach"):
            with self.subTest(command=command):
                result = subprocess.run(
                    ["bash", str(self.root / "install"), command],
                    check=False,
                    env=env,
                    text=True,
                    capture_output=True,
                )
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertIn("Run ./install first", result.stderr)
                self.assertNotIn("unexpected-setup", result.stderr)

        for name in ("brew", "sheldon"):
            self.shell_command(name, 'echo "$0 $*"\n')
        result = subprocess.run(
            ["bash", str(self.root / "install"), "update"],
            check=False,
            env=env,
            text=True,
            capture_output=True,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            [line.split("/")[-1] for line in result.stdout.splitlines()],
            ["brew upgrade", "sheldon lock --update", "brew cleanup"],
        )

        self.configure()
        python = self.root / ".venv/bin/python"
        python.parent.mkdir(parents=True)
        python.write_text('#!/bin/bash\nexec "$INSTALLER_TEST_PYTHON" "$@"\n')
        python.chmod(0o755)
        env["PYTHONPATH"] = str(self.root)
        env["INSTALLER_TEST_PYTHON"] = sys.executable
        for args in (["apply"], ["link", str(self.root / "home")]):
            with self.subTest(args=args):
                result = subprocess.run(
                    ["bash", str(self.root / "install"), *args],
                    check=False,
                    env=env,
                    text=True,
                    capture_output=True,
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertTrue((self.local_home / ".zshrc").is_symlink())

    def test_cleanup_is_not_a_public_command(self):
        with self.assertRaises(SystemExit) as error:
            main(["cleanup"], self.root)
        self.assertEqual(error.exception.code, 2)

    def test_failed_install_can_rerun_the_config_without_staging(self):
        self.init_git(commit=True)
        self.configure()
        with (
            patch("src.cli.run_shell", side_effect=RuntimeError("package failed")),
            self.assertRaisesRegex(RuntimeError, "package failed"),
        ):
            main(["install"], self.root)
        self.assertEqual(self.git("diff", "--cached", "--name-only"), "")
        with (
            patch("builtins.input") as ask,
            patch("src.cli.run_shell"),
        ):
            main(["install"], self.root)
            ask.assert_not_called()

    def run_fork(self, fail=False):
        commands = Path(self.temp.name) / "commands"
        commands.mkdir(exist_ok=True)
        gh = commands / "gh"
        gh.write_text(
            "#!/bin/bash\n"
            'printf "%s\\n" "$*" >> "$FORK_LOG"\n'
            'case "$1 $2" in\n'
            '  "api user") echo friend ;;\n'
            '  "repo fork") [[ "$FORK_FAIL" != 1 ]] ;;\n'
            '  "repo view") echo dotfiles ;;\n'
            "esac\n"
        )
        gh.chmod(0o755)
        return subprocess.run(
            ["bash", str(SOURCE / "src/system.sh"), "--fork"],
            cwd=self.root,
            input="",
            text=True,
            capture_output=True,
            env={
                **os.environ,
                "PATH": str(commands) + os.pathsep + os.environ["PATH"],
                "FORK_LOG": str(Path(self.temp.name) / "fork.log"),
                "FORK_FAIL": "1" if fail else "0",
            },
            check=False,
        )

    def test_explicit_fork_updates_origin_after_creation(self):
        self.init_git()
        origin = "https://github.com/source/dotfiles.git"
        self.git("remote", "add", "origin", origin)
        result = self.run_fork()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.git("remote").strip(), "origin")
        self.assertEqual(
            self.git("remote", "get-url", "origin").strip(),
            "https://github.com/friend/dotfiles.git",
        )

    def test_sync_isolates_first_failure_and_still_registers_agent(self):
        first = Mock(sync=Mock(side_effect=RuntimeError("invalid settings")))
        setup = replace(self.setup, apps=("vscode", "iterm"))
        second = Mock()
        with (
            patch.dict(
                apps.APPLICATIONS, {"vscode": lambda setup: first, "iterm": lambda setup: second}
            ),
            patch.object(apps, "install_agent") as register,
            self.assertRaisesRegex(RuntimeError, "invalid settings"),
        ):
            apps.sync_apps(setup, "install")
        first.sync.assert_called_once()
        second.sync.assert_called_once_with()
        register.assert_called_once_with(setup)

    def shell_command(self, name, content):
        directory = Path(self.temp.name) / "commands"
        directory.mkdir(exist_ok=True)
        script = directory / name
        script.write_text("#!/bin/bash\nset -euo pipefail\n" + content)
        script.chmod(0o755)
        return script

    def run_shell(self, name, *args, fail=False):
        return subprocess.run(
            [
                "bash",
                str(SOURCE / "src/system.sh"),
                "--" + name,
                *map(str, args),
            ],
            text=True,
            capture_output=True,
            env={
                **os.environ,
                "PATH": str(Path(self.temp.name) / "commands") + os.pathsep + os.environ["PATH"],
                "COMMAND_LOG": str(Path(self.temp.name) / "commands.log"),
                "COMMAND_FAIL": "1" if fail else "0",
            },
            check=False,
        )

    def test_package_install_uses_manifest_and_update_upgrades_everything(self):
        self.shell_command(
            "brew",
            'echo "brew $*" >> "$COMMAND_LOG"\n[[ "$COMMAND_FAIL" != 1 ]]\n',
        )
        self.shell_command("sheldon", 'echo "sheldon $*" >> "$COMMAND_LOG"\n')
        for action, expected in (
            ("install", ["brew bundle install --file=selected.Brewfile"]),
            ("update", ["brew upgrade", "sheldon lock --update", "brew cleanup"]),
        ):
            with self.subTest(action=action):
                arguments = ("selected.Brewfile",) if action == "install" else ()
                result = (
                    self.run_shell("update")
                    if action == "update"
                    else self.run_shell("packages", *arguments)
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                log = Path(self.temp.name) / "commands.log"
                self.assertEqual(log.read_text().splitlines(), expected)
                log.unlink()
        result = self.run_shell("update", fail=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(log.read_text().splitlines(), ["brew upgrade"])

    def test_update_without_terminal_tools_still_cleans_up(self):
        self.shell_command("brew", 'echo "$*" >> "$COMMAND_LOG"\n')
        self.shell_command("sheldon", "exit 1\n")
        with patch.dict(os.environ, {"BASH_FUNC_command%%": '() { [[ "$2" != sheldon ]]; }'}):
            result = self.run_shell("update")
        self.assertEqual(result.returncode, 0, result.stderr)
        log = Path(self.temp.name) / "commands.log"
        self.assertEqual(log.read_text().splitlines(), ["upgrade", "cleanup"])

    def test_linux_update_cleans_only_after_packages_and_plugins_succeed(self):
        self.shell_command("uname", "echo Linux\n")
        self.shell_command("sudo", 'exec "$@"\n')
        self.shell_command(
            "apt-get",
            'echo "apt-get $*" >> "$COMMAND_LOG"\n[[ "$COMMAND_FAIL" != 1 ]]\n',
        )
        self.shell_command("sheldon", 'echo "sheldon $*" >> "$COMMAND_LOG"\n')
        with patch.dict(os.environ, {"BASH_FUNC_source%%": "() { ID=ubuntu; }"}):
            result = self.run_shell("update")
            self.assertEqual(result.returncode, 0, result.stderr)
            log = Path(self.temp.name) / "commands.log"
            self.assertEqual(
                log.read_text().splitlines(),
                [
                    "apt-get update",
                    "apt-get upgrade -y",
                    "sheldon lock --update",
                    "apt-get clean",
                ],
            )
            log.unlink()
            result = self.run_shell("update", fail=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual(log.read_text().splitlines(), ["apt-get update"])

    def test_install_cleans_only_after_successful_apply(self):
        self.configure()
        events = []
        with (
            patch("src.cli.apply", side_effect=lambda *args, **kw: events.append("apply")) as apply,
            patch("src.cli.run_shell", side_effect=lambda *args: events.append(args)) as shell,
        ):
            main(["install"], self.root)
            self.assertEqual(events, ["apply", ("cleanup",)])
            shell.reset_mock()
            apply.side_effect = RuntimeError("apply failed")
            with self.assertRaisesRegex(RuntimeError, "apply failed"):
                main(["install"], self.root)
            shell.assert_not_called()

    def test_touch_id_preserves_enabled_entry_and_rejects_invalid_template(self):
        self.shell_command(
            "sudo", 'echo "$*" >> "$COMMAND_LOG"\n/usr/bin/install -m 0444 "${@: -2}"\n'
        )
        config = Path(self.temp.name) / "sudo_local"
        template = Path(self.temp.name) / "template"
        template.write_text("# PAM\n#auth sufficient pam_tid.so\naccount required pam_permit.so\n")
        result = self.run_shell("touch-id", config, template)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            config.read_text(),
            "# PAM\nauth sufficient pam_tid.so\naccount required pam_permit.so\n",
        )
        self.assertEqual(config.stat().st_mode & 0o777, 0o444)
        log = Path(self.temp.name) / "commands.log"
        before = log.read_text()
        result = self.run_shell("touch-id", config, template)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(log.read_text(), before)
        config.unlink()
        template.write_text("# no supported entry\n")
        result = self.run_shell("touch-id", config, template)
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(config.exists())
        self.assertEqual(log.read_text(), before)

    def test_fork_failure_never_changes_local_remotes(self):
        self.init_git()
        origin = "git@github.com:source/dotfiles.git"
        self.git("remote", "add", "origin", origin)
        result = self.run_fork(fail=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.git("remote").strip(), "origin")
        self.assertEqual(self.git("remote", "get-url", "origin").strip(), origin)

    def test_fork_leaves_existing_upstream_untouched(self):
        self.init_git()
        origin = "https://github.com/source/dotfiles.git"
        self.git("remote", "add", "origin", origin)
        self.git("remote", "add", "upstream", "https://github.com/other/dotfiles.git")
        result = self.run_fork()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            self.git("remote", "get-url", "upstream").strip(),
            "https://github.com/other/dotfiles.git",
        )

    def test_existing_configuration_is_backed_up(self):
        home = Path(self.temp.name) / "home"
        home.mkdir()
        destination = home / ".zshrc"
        destination.write_text("personal settings")
        with patch.object(configuration.Path, "home", return_value=home):
            configuration.link(self.root / "home/.zshrc", destination, root=self.root)
        self.assertTrue(destination.is_symlink())
        (backup,) = (self.root / ".private/backups/links").glob("*/.zshrc")
        self.assertEqual(backup.read_text(), "personal settings")

    def test_sync_agent_invokes_installed_code_and_does_not_reload_unchanged(self):
        source = self.root / "src/apps/vscode.py"
        source.parent.mkdir(parents=True)
        source.write_text("# watched adapter\n")
        home = Path(self.temp.name) / "home"
        state = home / "state"
        state.mkdir(parents=True)
        setup = replace(self.setup, apps=("vscode", "codex"))
        with (
            patch.object(configuration.Path, "home", return_value=home),
            patch.object(apps.subprocess, "run") as run,
        ):
            codex_adapter = apps.Codex(setup)
            run.return_value.returncode = 113
            apps.install_agent(setup)
            run.return_value.returncode = 0
            agent = home / "Library/LaunchAgents/com.dotfiles.sync.plist"
            data = plistlib.loads(agent.read_bytes())
            self.assertEqual(
                data["ProgramArguments"],
                [sys.executable, "-I", "-B", str(setup.state / "sync.pyz")],
            )
            self.assertEqual(data["WorkingDirectory"], str(self.root.resolve()))
            self.assertNotIn(str(setup.root / "config/setup.yaml"), data["WatchPaths"])
            self.assertNotIn(str(setup.root / "src/apps/vscode.py"), data["WatchPaths"])
            self.assertIn(str(codex_adapter.SHARED), data["WatchPaths"])
            self.assertIn(str(codex_adapter.PRIVATE), data["WatchPaths"])
            self.assertIn(str(home / ".codex/config.toml"), data["WatchPaths"])
            self.assertNotIn(str(home / ".codex"), data["WatchPaths"])
            self.assertEqual((setup.state / "sync.pyz").read_bytes(), apps.agent_program())
            apps.install_agent(setup)
            self.assertEqual(run.call_count, 3)
            run.assert_called_with(
                ["launchctl", "print", f"gui/{os.getuid()}/com.dotfiles.sync"],
                capture_output=True,
                check=False,
            )
            run.side_effect = [
                SimpleNamespace(returncode=113),
                subprocess.CalledProcessError(5, "launchctl"),
            ]
            with self.assertRaises(subprocess.CalledProcessError):
                apps.install_agent(setup)
            run.side_effect = [SimpleNamespace(returncode=113), run.return_value]
            apps.install_agent(setup)
            run.assert_called_with(
                ["launchctl", "bootstrap", f"gui/{os.getuid()}", str(agent)], check=True
            )

    def test_installed_sync_does_not_import_checkout_code(self):
        program = self.local_home / "sync.pyz"
        program.write_bytes(apps.agent_program())
        (self.root / "src").mkdir()
        (self.root / "src/__init__.py").write_text("raise AssertionError('checkout imported')")
        self.configure()
        result = subprocess.run(
            [sys.executable, "-I", "-B", str(program)],
            check=False,
            cwd=self.root,
            env={**os.environ, "HOME": str(self.local_home), "PYTHONPATH": str(self.root)},
            capture_output=True,
            text=True,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue((self.local_home / ".local/state/dotfiles/sync.lock").exists())

    def test_shared_preference_writer_keeps_private_permissions_and_content(self):
        path = Path(self.temp.name) / "preferences/settings.json"
        write_if_changed(path, "settings\n")
        self.assertEqual(path.read_text(), "settings\n")
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        write_if_changed(path, "updated\n")
        self.assertEqual(path.read_text(), "updated\n")

    def test_unsupported_platform_stops_before_any_operation(self):
        with (
            patch("src.cli.sys.platform", "win32"),
            patch("src.cli.run_shell") as operation,
            self.assertRaises(SystemExit),
            patch("sys.stderr") as stderr,
        ):
            main(["apply"], self.root)
        diagnostic = "".join(call.args[0] for call in stderr.write.call_args_list)
        self.assertIn("supports macOS and Ubuntu Linux only", diagnostic)
        operation.assert_not_called()

    def test_apply_and_sync_use_config_without_installing(self):
        self.configure()
        with (
            patch("builtins.input") as ask,
            patch("src.cli.run_shell") as install,
            patch.object(configuration, "apply") as apply,
        ):
            main(["apply"], self.root)
            apply.assert_called_once()
            install.assert_not_called()
            ask.assert_not_called()
        with patch.object(apps, "sync_apps") as sync:
            main(["sync"], self.root)
            sync.assert_called_once_with(model.load_setup(self.root), "sync")

    def test_app_dispatch_distinguishes_install_from_apply(self):
        self.configure("vscode")
        for command in ("install", "apply"):
            with (
                self.subTest(command=command),
                patch.object(apps, "sync_apps") as sync,
                patch.object(configuration.subprocess, "run"),
            ):
                main([command], self.root)
                sync.assert_called_once_with(model.load_setup(self.root), command)

    def test_update_only_upgrades_packages_and_plugins_without_loading_settings(self):
        for platform in ("darwin", "linux"):
            with (
                self.subTest(platform=platform),
                patch("src.cli.sys.platform", platform),
                patch("src.cli.load_setup") as catalog,
                patch("src.cli.run_shell") as update,
                patch.object(apps, "sync_apps") as sync,
            ):
                main(["update"], self.root)
            update.assert_called_once_with("update")
            catalog.assert_not_called()
            sync.assert_not_called()


if __name__ == "__main__":
    unittest.main()

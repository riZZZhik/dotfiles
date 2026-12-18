"""Exercise the Git shortcut against disposable local repositories."""

import subprocess
import tempfile
import unittest
from pathlib import Path

SOURCE = Path(__file__).resolve().parents[1]


class GitShortcutTests(unittest.TestCase):
    def test_gud_deletes_branch_after_squash_merge(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            remote, checkout = root / "remote.git", root / "checkout"

            def git(*args, cwd=root):
                return subprocess.check_output(
                    ["git", *args], cwd=cwd, text=True, stderr=subprocess.STDOUT
                )

            git("init", "--bare", "--initial-branch=main", str(remote))
            git("clone", str(remote), str(checkout))
            git("config", "user.name", "Fixture", cwd=checkout)
            git("config", "user.email", "fixture@example.test", cwd=checkout)
            (checkout / "file").write_text("base\n")
            git("add", "file", cwd=checkout)
            git("commit", "-m", "base", cwd=checkout)
            git("push", "-u", "origin", "main", cwd=checkout)
            git("switch", "-c", "feature", cwd=checkout)
            (checkout / "file").write_text("unmerged\n")
            git("commit", "-am", "unmerged", cwd=checkout)
            git("switch", "main", cwd=checkout)
            git("merge", "--squash", "feature", cwd=checkout)
            git("commit", "-m", "squash", cwd=checkout)
            git("push", "origin", "main", cwd=checkout)
            git("switch", "feature", cwd=checkout)
            script = '_exists() { return 1; }; source "$1"; gud'

            def gud():
                return subprocess.run(
                    ["zsh", "-f", "-c", script, "fixture", str(SOURCE / "home/.aliases.zsh")],
                    cwd=checkout,
                    check=False,
                    text=True,
                    capture_output=True,
                )

            result = gud()
            self.assertEqual(git("branch", "--show-current", cwd=checkout).strip(), "main")
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertEqual(git("branch", "--list", "feature", cwd=checkout), "")

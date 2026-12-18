"""Install software, link dotfiles and apply settings."""

from __future__ import annotations

import argparse
import os
import shlex
import subprocess
import sys
import tempfile
from pathlib import Path

from . import apps
from .config import CODEX_LINKS, ROOT, Setup, load_setup
from .detach import detach
from .links import link, link_home


def run_shell(name, *args, **kwargs):
    return subprocess.run(
        ["bash", str(ROOT / "src/system.sh"), "--" + name, *map(str, args)],
        check=True,
        **kwargs,
    )


def install_macos_packages(packages):
    def literal(name):
        # Single-quoted Ruby strings keep package names free of interpolation.
        return "'" + name.replace("\\", "\\\\").replace("'", "\\'") + "'"

    lines = [
        f"{kind} {literal(name)}"
        for kind in ("brew", "cask")
        for name in dict.fromkeys(packages.get(kind, []))
    ]
    for name, app_id in packages.get("mas", {}).items():
        lines.append(f"mas {literal(name)}, id: {app_id}")
    if lines:
        with tempfile.NamedTemporaryFile("w", suffix=".Brewfile") as manifest:
            manifest.write("\n".join(lines) + "\n")
            manifest.flush()
            run_shell("packages", manifest.name)


def apply(setup: Setup, command="apply"):
    root, copies = setup.root, setup.copies
    linux = sys.platform == "linux"
    if "home" in copies and not (root / "home").is_dir():
        raise RuntimeError("Restore the repository home/ directory before applying dotfiles.")
    links = {}
    if "codex" in copies:
        for name, target in CODEX_LINKS.items():
            if linux and name == "keybindings.json":
                continue
            source = root / "config/codex" / name
            if not source.is_file():
                raise RuntimeError(f"Restore missing selected configuration first: {source}")
            links[source] = Path.home() / target
    if command == "install":
        if linux:
            from .linux import install_packages

            install_packages(setup.packages.get("apt", []), setup.packages.get("release", []))
        else:
            install_macos_packages(setup.packages)

    if "home" in copies:
        excluded = {".config/karabiner", ".config/linearmouse"} if linux else set()
        link_home(root / "home", Path.home(), root=root, excluded=excluded)
        run_shell("plugins")
        if linux:
            from .linux import set_zsh_default

            set_zsh_default()
    for source, target in links.items():
        link(source, target, root=root)

    if command == "install" and "macos" in copies and "macos" in setup.settings:
        settings = setup.settings["macos"]
        touch_id = settings["touch_id"]
        if touch_id["enabled"]:
            run_shell("touch-id", setup.path(touch_id["path"]), setup.path(touch_id["template"]))
        macos_preferences(settings)
    if command == "install" and "vscode" in copies:
        for association in setup.settings.get("vscode", {}).get("file_associations", []):
            subprocess.run(shlex.split(association), check=True)
    apps.sync_apps(setup, command)


def macos_preferences(settings):
    subprocess.run(["osascript", "-e", 'tell application "System Preferences" to quit'], check=True)
    for command in settings["defaults"]:
        subprocess.run(shlex.split(command), check=True)
    for name in settings["restart"]:
        subprocess.run(["killall", name], capture_output=True, check=False)


def main(argv=None, root=ROOT):
    parser = argparse.ArgumentParser(prog="./install", description=__doc__)
    parser.add_argument(
        "command",
        choices=["install", "apply", "update", "sync", "link", "fork", "detach"],
        nargs="?",
        default="install",
    )
    parser.add_argument("source", nargs="?", type=Path, help="Repository settings to link")
    parser.add_argument("destination", nargs="?", help="Home-relative destination for link")
    args = parser.parse_args(argv)
    if sys.platform not in {"darwin", "linux"}:
        parser.error("This installer supports macOS and Ubuntu Linux only.")
    os.environ["PATH"] = (
        f"{Path.home() / '.local/bin'}:/opt/homebrew/bin:/usr/local/bin:"
        + os.environ.get("PATH", "")
    )
    command = args.command
    if command == "link":
        if args.source is None or not args.source.exists():
            parser.error("link requires an existing source")
        if not args.source.is_dir() and args.destination is None:
            parser.error("link requires a destination for a file source")
        source = args.source.resolve()
        home = Path.home()
        if home.resolve().is_relative_to(source):
            parser.error("the source must not contain your home directory")
        destination = home
        if args.destination is not None:
            relative = Path(args.destination)
            if not relative.parts or relative.is_absolute() or ".." in relative.parts:
                parser.error("link destination must be a nonempty home-relative path")
            destination = home / relative
            # Reject a destination parent symlink escaping the user home.
            if not destination.parent.resolve().is_relative_to(home.resolve()):
                parser.error("link destination must remain inside your home")
        link_home(source, destination, root=root)
        print("Dotfiles linked.")
        return
    if args.source is not None or args.destination is not None:
        parser.error("source and destination are only valid with link")
    if command == "detach":
        detach(load_setup(root))
        return
    if command == "update":
        run_shell("update")
        return

    if command == "fork":
        run_shell("fork", cwd=root)
        return
    setup = load_setup(root)
    if command == "sync":
        apps.sync_apps(setup, "sync")
        return
    apply(setup, command=command)
    if command == "install":
        run_shell("cleanup")
    print("Dotfiles applied. Review changes, then stage, commit and push them yourself.")


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        raise SystemExit("Interrupted.") from None

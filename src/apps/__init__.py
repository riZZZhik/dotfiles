"""Coordinate selected application sync and its launch agent."""

from __future__ import annotations

import fcntl
import io
import os
import plistlib
import subprocess
import sys
import zipfile
from pathlib import Path

from ..config import Setup
from .base import App, write_if_changed
from .codex import Codex as Codex
from .iterm import ITerm as ITerm
from .vscode import VSCode as VSCode

APPLICATIONS: dict[str, type[App]] = {"vscode": VSCode, "iterm": ITerm, "codex": Codex}


def sync_apps(setup: Setup, command="sync"):
    """Serialize manual and scheduled runs. A broken app cannot block the rest."""
    installing = command == "install"
    exports = setup.apps if setup.sync["enabled"] else ()
    selected = [
        name
        for name in setup.copies
        if name in APPLICATIONS and (installing or (command == "apply" and name == "iterm"))
    ]
    errors = []
    setup.state.mkdir(mode=0o700, parents=True, exist_ok=True)
    with (setup.state / "sync.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        for name in dict.fromkeys([*selected, *exports]):
            try:
                app = APPLICATIONS[name](setup)
                if installing and name in setup.copies:
                    app.install()
                elif not app.marker.exists():
                    if name in setup.copies:
                        raise RuntimeError(f"Finish ./install before syncing {name} settings.")
                    app.install(copy_settings=False)
                    continue
                if name == "iterm" and name in selected and not installing:
                    app.apply(export=name in exports)
                elif name in exports:
                    app.sync()
            except Exception as error:  # noqa: BLE001 - re-raised after the other apps finish
                error.add_note(f"While syncing {name}")
                errors.append(error)
        if command in {"install", "apply"}:
            install_agent(setup)
    if len(errors) == 1:
        raise errors[0]
    if errors:
        raise ExceptionGroup("App sync failed", errors)


def agent_program() -> bytes:
    """A deterministic Python zipapp. Only install/apply publishes new code."""
    source = Path(__file__).resolve().parents[1]
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr(
            zipfile.ZipInfo("__main__.py"),
            "from pathlib import Path\nfrom src.config import load_setup\n"
            "from src.apps import sync_apps\nsync_apps(load_setup(Path.cwd()))\n",
        )
        archive.writestr(zipfile.ZipInfo("src/__init__.py"), "")
        for path in [source / "config.py", *sorted((source / "apps").glob("*.py"))]:
            archive.writestr(
                zipfile.ZipInfo("src/" + path.relative_to(source).as_posix()), path.read_bytes()
            )
    return buffer.getvalue()


def install_agent(setup: Setup, *, remove: bool = False):
    if sys.platform != "darwin":
        return
    config, root = setup.sync, setup.root
    agent = setup.path(config["agent"])
    domain = f"gui/{os.getuid()}"
    service = f"{domain}/{config['label']}"
    if agent.is_symlink():
        raise RuntimeError(f"Refusing a symlinked LaunchAgent: {agent}")
    original = agent.read_bytes() if agent.exists() else None
    enabled = setup.apps and config.get("enabled", True)
    if not remove and not enabled and original is None:
        return
    if original is not None:
        existing = plistlib.loads(original)
        directory = existing.get("WorkingDirectory")
        if (
            existing.get("Label") != config["label"]
            or not directory
            or not Path(directory).is_absolute()
            or Path(directory).resolve() != root.resolve()
        ):
            raise RuntimeError(f"Refusing an unrelated LaunchAgent from another checkout: {agent}")
    status = subprocess.run(["launchctl", "print", service], capture_output=True, check=False)
    if status.returncode not in (0, 113):  # launchctl returns 113 for a missing service.
        status.check_returncode()
    loaded = status.returncode == 0
    if loaded and original is None:
        raise RuntimeError("Cannot verify sync ownership without its LaunchAgent plist.")
    content = None
    if not remove and enabled:
        content = agent_plist(setup)
        write_if_changed(setup.state / "sync.pyz", agent_program())
    if agent.is_symlink() or (agent.read_bytes() if agent.exists() else None) != original:
        raise RuntimeError("LaunchAgent changed during preflight; retry.")
    if loaded:
        if content == original:
            return
        subprocess.run(["launchctl", "bootout", service], check=True)
    if content is None:
        agent.unlink(missing_ok=True)
        return
    setup.state.mkdir(parents=True, exist_ok=True)
    (setup.state / "sync.log").touch(mode=0o600, exist_ok=True)
    write_if_changed(agent, content)
    subprocess.run(["launchctl", "bootstrap", domain, str(agent)], check=True)


def agent_plist(setup: Setup) -> bytes:
    root, config = setup.root, setup.sync
    watch = []
    for name in setup.apps:
        watch.extend(APPLICATIONS[name](setup).WATCH_PATHS)
    return plistlib.dumps(
        {
            "Label": config["label"],
            "ProgramArguments": [sys.executable, "-I", "-B", str(setup.state / "sync.pyz")],
            "WorkingDirectory": str(root),
            "WatchPaths": [str(path) for path in watch],
            "StartInterval": config["interval_seconds"],
            "RunAtLoad": config["run_at_load"],
            "StandardErrorPath": str(setup.state / "sync.log"),
        }
    )

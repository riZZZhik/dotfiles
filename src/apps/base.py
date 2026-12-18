"""Common application configuration, backups and atomic file writes."""

from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
from pathlib import Path
from typing import Any, ClassVar

from ..config import Setup


def save_backup(content: bytes, directory: Path, name: str, suffix: str) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(
        prefix=name + "-", suffix=suffix, dir=directory, delete=False
    ) as output:
        output.write(content)
        return Path(output.name)


def write_if_changed(target: Path, content: str | bytes, backups: Path | None = None) -> None:
    """Atomically replace generated files, keeping private data owner-readable."""
    target.parent.mkdir(parents=True, exist_ok=True)
    data = content.encode() if isinstance(content, str) else content
    if not target.is_symlink() and target.exists() and target.read_bytes() == data:
        if target.stat().st_mode & 0o777 != 0o600:
            target.chmod(0o600)
        return
    if backups is not None and target.exists():
        backup = save_backup(target.read_bytes(), backups, target.stem, target.suffix)
        print(f"Preserved {target} at {backup}")
    descriptor, temporary = tempfile.mkstemp(dir=target.parent, prefix=".dotfiles-")
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(data)
        os.replace(temporary, target)
    finally:
        Path(temporary).unlink(missing_ok=True)


def digest(data: bytes | str) -> str:
    return hashlib.sha256(data.encode() if isinstance(data, str) else data).hexdigest()


def fingerprint(path: Path) -> str | None:
    if path.is_symlink():
        raise ValueError(f"Refusing a symlinked sync file: {path}")
    return digest(path.read_bytes()) if path.exists() else None


class App:
    NAME: str
    DEFAULTS: ClassVar[dict]
    WATCH_PATHS: tuple[Path, ...]

    def __init__(self, setup: Setup):
        self.setup = setup
        self.CONFIG = self.DEFAULTS | setup.settings.get(self.NAME, {})
        self.SHARED = setup.path(self.CONFIG["shared"])
        self.BACKUPS = setup.path(self.CONFIG["backups"])

    @staticmethod
    def sensitive_key(key: str) -> bool:
        return bool(re.search(r"password|secret|token|api.?key", key, re.IGNORECASE))

    def local_data(self, value: Any) -> bool:
        if isinstance(value, str):
            return "/Users/" in value or str(Path.home()) in value
        if isinstance(value, dict):
            return any(
                self.sensitive_key(k) or self.local_data(k) or self.local_data(v)
                for k, v in value.items()
            )
        if isinstance(value, list):
            return any(self.local_data(v) for v in value)
        return False

    @property
    def marker(self) -> Path:
        return self.setup.state / self.NAME / "installed"

    def install(self, *, copy_settings: bool = True) -> None:
        if self.marker.exists():
            return
        if copy_settings:
            self.copy_settings()
        else:
            self.adopt_settings()
        write_if_changed(self.marker, "Installed\n")

    def adopt_settings(self) -> None:
        """Keep existing settings when no preset is selected."""
        self.sync()

    @property
    def fingerprints(self) -> Path:
        return self.marker.with_name("fingerprints.json")

    def previous(self) -> dict:
        if not self.fingerprints.exists():
            return {}
        return json.loads(self.fingerprints.read_text())

    def record(self, values: dict) -> None:
        write_if_changed(self.fingerprints, json.dumps(values, sort_keys=True) + "\n")

    def write(self, target: Path, content: str) -> None:
        write_if_changed(target, content, self.BACKUPS)

    def save_backup(self, content: bytes, name: str, suffix: str) -> None:
        backup = save_backup(content, self.BACKUPS, name, suffix)
        print(f"Preserved {name} at {backup}")

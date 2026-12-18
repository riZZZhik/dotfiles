"""Home links and backups shared by the public and private installers."""

import shutil
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def link(source, destination, *, root=ROOT):
    if destination.resolve() == source.resolve():
        return
    destination.parent.mkdir(parents=True, exist_ok=True)
    if destination.is_symlink():
        destination.unlink()
    else:
        preserve(destination, root=root)
    destination.symlink_to(source, target_is_directory=source.is_dir())


def preserve(destination, *, root=ROOT):
    if destination.exists():
        directory = root / ".private/backups/links"
        directory.mkdir(parents=True, exist_ok=True)
        backup = Path(tempfile.mkdtemp(prefix="backup-", dir=directory)) / destination.name
        shutil.move(str(destination), backup)
        print(f"Preserved {destination} at {backup}")


def link_home(source, destination, *, root=ROOT, excluded=frozenset(), relative=Path()):
    if relative.as_posix() in excluded:
        return
    if not source.is_dir() or source.is_symlink():
        link(source, destination, root=root)
        return
    if destination.is_symlink():
        if destination.resolve() == source.resolve():
            return
        destination.unlink()
    elif destination.exists() and not destination.is_dir():
        preserve(destination, root=root)
    destination.mkdir(parents=True, exist_ok=True)
    for entry in source.iterdir():
        link_home(
            entry,
            destination / entry.name,
            root=root,
            excluded=excluded,
            relative=relative / entry.name,
        )

"""User choices shared by installation and synchronization."""

import sys
from dataclasses import dataclass, field
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
APPS = {"codex", "vscode", "iterm"}
CODEX_LINKS = {"AGENTS.md": ".codex/AGENTS.md", "keybindings.json": ".codex/keybindings.json"}


@dataclass(frozen=True)
class Setup:
    root: Path
    settings: dict
    sync: dict
    copies: tuple[str, ...]
    apps: tuple[str, ...]
    packages: dict = field(default_factory=dict)

    def path(self, value: str) -> Path:
        return Path.home() / value[2:] if value.startswith("~/") else self.root / value

    @property
    def state(self) -> Path:
        return self.path(self.sync["state"])


def selection(name, values, supported):
    if (
        not isinstance(values, list)
        or any(not isinstance(item, str) or item not in supported for item in values)
        or len(values) != len(set(values))
    ):
        raise ValueError(f"{name} must list unique choices from {sorted(supported)}.")
    return tuple(v for v in values if sys.platform != "linux" or v in {"home", "codex"})


def collect_targets(document):
    settings, packages = {}, {}
    for name, target in document.items():
        if name in {"sync", "copy_settings"}:
            continue
        if not isinstance(name, str) or not name.startswith("setup-"):
            raise ValueError(f"Unknown setup entry: {name}")
        if target is None:
            continue
        if not isinstance(target, dict) or target.keys() - {
            "title",
            "description",
            "apps",
            "settings",
        }:
            raise ValueError(f"Invalid setup target: {name}")
        preferences = target.get("settings", {})
        if not isinstance(preferences, dict) or settings.keys() & preferences.keys():
            raise ValueError(f"Invalid or duplicate settings in {name}")
        settings.update(preferences)
        software = target.get("apps")
        if software is None:
            continue
        if not isinstance(software, dict) or software.keys() - {
            "brew",
            "cask",
            "mas",
            "apt",
            "release",
        }:
            raise ValueError(f"Invalid package groups in {name}.apps")
        for kind, entries in software.items():
            if entries is None:  # The last package was commented out.
                continue
            if kind == "mas":
                if not isinstance(entries, dict) or any(
                    type(app_id) is not int or app_id <= 0 for app_id in entries.values()
                ):
                    raise ValueError(f"{name}.apps.mas must map names to App Store IDs.")
            elif not isinstance(entries, list):
                raise ValueError(f"Invalid package list: {name}.apps.{kind}")
            if any(
                not isinstance(item, str) or not item or item.startswith("-") for item in entries
            ):
                raise ValueError(f"Invalid package name in {name}.apps.{kind}")
            if kind == "mas":
                packages.setdefault(kind, {}).update(entries)
            else:
                packages.setdefault(kind, []).extend(entries)
    return settings, packages


def load_setup(root: Path = ROOT) -> Setup:
    document = yaml.safe_load((root / "config/setup.yaml").read_text())
    settings, packages = collect_targets(document)
    sync = {
        "state": "~/.local/state/dotfiles",
        "agent": "~/Library/LaunchAgents/com.dotfiles.sync.plist",
        "label": "com.dotfiles.sync",
        **document["sync"],
    }
    if type(sync["enabled"]) is not bool:
        raise ValueError("sync.enabled must be true or false.")
    return Setup(
        root.resolve(),
        settings,
        sync,
        selection("copy_settings", document["copy_settings"], APPS | {"macos", "home"}),
        selection("sync.apps", sync["apps"], APPS),
        packages,
    )

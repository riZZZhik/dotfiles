"""Export portable iTerm changes. Only an explicit, closed-app apply imports a pull."""

from __future__ import annotations

import json
import math
import plistlib
import re
import subprocess
import tempfile
import uuid
from pathlib import Path
from typing import ClassVar

from .base import App, digest, fingerprint, write_if_changed


class ITerm(App):
    NAME = "iterm"
    DEFAULTS: ClassVar[dict] = {
        "domain": "com.googlecode.iterm2",
        "process": "iTerm2",
        "shared": "config/iterm2",
        "profiles": "~/Library/Application Support/iTerm2/DynamicProfiles",
        "backups": ".private/backups/iterm2",
    }

    def __init__(self, setup):
        super().__init__(setup)
        self.DOMAIN = self.CONFIG["domain"]
        self.profiles = setup.path(self.CONFIG["profiles"])
        self.PREFERENCES = Path.home() / "Library/Preferences" / (self.DOMAIN + ".plist")
        self.preset = self.SHARED / "settings.json"
        self.WATCH_PATHS = (self.PREFERENCES, self.profiles, self.preset)

    def read_preferences(self) -> tuple[dict, bytes]:
        raw = subprocess.run(
            ["defaults", "export", self.DOMAIN, "-"], check=True, capture_output=True
        ).stdout
        # Native conversion preserves control characters in hotkey definitions.
        exported = subprocess.run(
            ["plutil", "-convert", "binary1", "-o", "-", "-"],
            input=raw,
            check=True,
            capture_output=True,
        ).stdout
        original = plistlib.loads(exported)
        if not original.get("New Bookmarks"):
            raise RuntimeError("Open iTerm once, then quit it normally and rerun ./install.")
        return original, exported

    def require_closed(self):
        running = subprocess.run(
            ["pgrep", "-x", self.CONFIG["process"]], stdout=subprocess.DEVNULL, check=False
        )
        if running.returncode == 0:
            raise RuntimeError("Quit iTerm normally before importing preferences.")
        if running.returncode != 1:
            running.check_returncode()

    def copy_settings(self):
        self.reconcile("install")

    def sync(self):
        self.reconcile("sync")

    def apply(self, *, export=True):
        self.reconcile("apply", export=export)

    def dynamic_files(self):
        return {p: fingerprint(p) for p in sorted(self.profiles.glob("*.json"))}

    def with_dynamic(self, native, files):
        # iTerm can also store the effective profile, including inherited values.
        # Its owning JSON file may contain only a few overrides.
        profiles = {p["Guid"]: p for p in native["New Bookmarks"]}
        if len(profiles) != len(native["New Bookmarks"]):
            raise ValueError("Duplicate iTerm profile GUID.")
        owners = {}
        for source in files:
            for profile in json.loads(source.read_text())["Profiles"]:
                guid = profile["Guid"]
                if guid in owners or (
                    guid in profiles and not profiles[guid].get("Is Dynamic Profile")
                ):
                    raise ValueError("Ambiguous dynamic iTerm profile ownership.")
                owners[guid] = source
                effective = {**profiles.get(guid, {}), "Is Dynamic Profile": True}
                for key, value in profile.items():
                    if not equal_override(effective.get(key), value):
                        effective[key] = value
                profiles[guid] = effective
        return {**native, "New Bookmarks": list(profiles.values())}, owners

    def reconcile(self, operation, *, export=True):
        initial = operation == "install"
        previous = self.previous()
        before = fingerprint(self.preset)
        tracked = bool(previous) or self.marker.exists()
        if (initial or tracked) and not before:
            raise FileNotFoundError("Restore the missing iTerm preset before syncing.")
        saved = json.loads(self.preset.read_text())["Preferences"] if initial or tracked else None
        native, raw = self.read_preferences()
        files = self.dynamic_files()
        current, owners = self.with_dynamic(native, files)
        # Native GUIDs never leave local state. Keep IDs across reorder and rename.
        ids, next_id = profile_ids(current, previous.get("profiles", {}), previous.get("next", 1))
        local = self.portable(current, ids)
        local_hash = signature(local)
        incoming = tracked and before != previous.get("preset") and signature(saved) != local_hash

        def recheck():
            if (
                self.read_preferences()[0] != native
                or self.dynamic_files() != files
                or fingerprint(self.preset) != before
            ):
                raise RuntimeError("iTerm changed during sync. Retry.")

        if initial or incoming:
            if not initial:
                if local_hash != previous.get("local"):
                    raise RuntimeError(
                        "iTerm conflict. Reconcile local and preset changes before syncing."
                    )
                if operation != "apply":
                    raise RuntimeError(
                        "iTerm preset changed. Include iterm in copy_settings, quit iTerm and run ./install apply."
                    )
            self.require_closed()
            if native.get("LoadPrefsFromCustomFolder"):
                raise RuntimeError("Disable iTerm's custom preferences folder before importing.")
            restored, ids = self.merged(current, saved, {} if initial else ids)
            local_hash = signature(self.portable(restored, ids))
            if not initial and local_hash != signature(saved):
                raise ValueError(
                    "Cannot safely apply iTerm deletions or private fields. Review the preset."
                )
            updates = self.split_dynamic(restored, current, native, owners)
            recheck()
            self.import_settings(restored, raw, updates)
            result, _ = self.with_dynamic(self.read_preferences()[0], self.dynamic_files())
            if signature(self.portable(result, ids)) != local_hash:
                raise RuntimeError("iTerm import did not round-trip. Check the saved backup.")
            next_id = max(next_id, next_profile_id(ids))
        elif not export:
            return
        elif signature(saved) != local_hash:
            recheck()
            content = json.dumps({"Preferences": local}, indent=2, ensure_ascii=False) + "\n"
            write_if_changed(self.preset, content)
            before = digest(content)
        self.record({"preset": before, "local": local_hash, "profiles": ids, "next": next_id})

    def split_dynamic(self, restored, current, native, owners):
        """Keep dynamic edits in their original files, preserving unrelated entries."""
        originals = {p["Guid"]: p for p in current["New Bookmarks"]}
        native_ids = {p["Guid"] for p in native["New Bookmarks"]}
        updates = {}
        bookmarks = []
        for profile in restored["New Bookmarks"]:
            guid = profile["Guid"]
            if not profile.get("Is Dynamic Profile") or guid in native_ids:
                bookmarks.append(profile)
            if guid in owners and originals[guid] != profile:
                path = owners[guid]
                if path not in updates:
                    updates[path] = json.loads(path.read_text())
                item = next(p for p in updates[path]["Profiles"] if p["Guid"] == guid)
                # Write only changed overrides. Copying the whole profile would
                # freeze inherited fields and potentially replace local commands.
                for key, value in profile.items():
                    if originals[guid].get(key) != value:
                        if key in item and not equal_override(item[key], originals[guid].get(key)):
                            raise ValueError("Dynamic profile has unapplied local edits.")
                        item[key] = value
            elif profile.get("Is Dynamic Profile") and guid not in originals:
                updates[self.profiles / f"dotfiles-{guid}.json"] = {"Profiles": [profile]}
        restored["New Bookmarks"] = bookmarks
        return updates

    def import_settings(self, restored, raw, updates):
        self.require_closed()
        self.save_backup(raw, "preferences", ".plist")
        with tempfile.NamedTemporaryFile(suffix=".plist") as merged:
            merged.write(plistlib.dumps(restored, fmt=plistlib.FMT_BINARY))
            merged.flush()
            subprocess.run(["defaults", "import", self.DOMAIN, merged.name], check=True)
        for path, data in updates.items():
            self.write(path, json.dumps(data, indent=2, ensure_ascii=False) + "\n")

    def portable(self, data, guids: dict[str, str], key=""):
        if isinstance(data, dict):
            if "Action" in data and isinstance(data.get("Text"), str):
                text = data["Text"]
                if (
                    text not in guids
                    and len(text) > 1
                    and not re.fullmatch(r"(?:0x[0-9a-fA-F]+\s*)+", text)
                ):
                    return None
            result = {}
            private_keys = {
                "Command",
                "Custom Directory",
                "Working Directory",
                "Bound Hosts",
                "Triggers",
                "Initial Text",
                "Environment",
                "Badge Text",
                "Dynamic Profile",
                "PrefsCustomFolder",
                "LoadPrefsFromCustomFolder",
                "Screen",
                "Space",
                "Window Frame",
                "Window Position",
                "Window Size",
                "Window Arrangements",
                "Default Arrangement Name",
                "iTerm Version",
                "HotkeyMigratedFromSingleToMulti",
                "AitermURL",
            }
            for name, value in data.items():
                if (
                    name in private_keys
                    or self.local_data(name)
                    or self.sensitive_key(name)
                    or name.startswith(("NoSync", "NS", "SU", "Apple"))
                ):
                    continue
                exported = self.portable(value, guids, name)
                if exported is not None:
                    result[name] = exported
            return result
        if isinstance(data, list):
            return [
                value for item in data if (value := self.portable(item, guids, key)) is not None
            ]
        if isinstance(data, str):
            if data in guids:
                return guids[data]
            if (
                self.local_data(data)
                or data.startswith(("/", "~/", "file://"))
                or "guid" in key.lower()
                or re.search(r"[0-9A-Fa-f]{8}(?:-[0-9A-Fa-f]{4}){3}-[0-9A-Fa-f]{12}", data)
            ):
                return None
            return data
        return data if isinstance(data, (int, float, bool)) else None

    def merged(self, current, saved, ids):
        native = current["New Bookmarks"]
        profiles = saved["New Bookmarks"]
        for group in (profiles, native):
            if (
                not group
                or len({p["Name"] for p in group}) != len(group)
                or len({p["Guid"] for p in group}) != len(group)
            ):
                raise ValueError("Ambiguous iTerm profile identity.")
        existing = {p["Guid"]: p for p in native}
        by_name = {p["Name"]: p["Guid"] for p in native}
        identities = {v: k for k, v in ids.items()}
        for p in profiles:
            label = p["Guid"]
            if not re.fullmatch(r"profile-[1-9]\d*", label):
                raise ValueError("Invalid portable iTerm profile ID.")
            if label not in identities:
                guid = by_name.get(p["Name"])
                if guid and ids:
                    raise ValueError("Incoming iTerm profile collides with an existing name.")
                identities[label] = guid or str(uuid.uuid4()).upper()
            original = existing.get(identities[label], {})
            if original and bool(original.get("Is Dynamic Profile")) != bool(
                p.get("Is Dynamic Profile")
            ):
                raise ValueError("Cannot switch iTerm profile ownership.")
        if self.portable(saved, {key: key for key in identities}) != saved:
            raise ValueError("Private fields in iTerm preset.")

        def remap(value):
            if isinstance(value, dict):
                return {key: remap(item) for key, item in value.items()}
            if isinstance(value, list):
                return [remap(item) for item in value]
            return identities.get(value, value) if isinstance(value, str) else value

        def merge(local, shared):
            if isinstance(local, dict) and isinstance(shared, dict):
                if "Command" in local and "Custom Command" in local:
                    shared = {**shared, "Custom Command": local["Custom Command"]}
                return {
                    key: merge(local.get(key), value) if key in shared else value
                    for key, value in (local | shared).items()
                }
            if isinstance(local, list) and local != shared and self.portable(local, ids) != local:
                raise ValueError("Cannot replace an iTerm list containing private fields.")
            return shared

        portable = remap(saved)
        restored = merge(
            current, {key: value for key, value in portable.items() if key != "New Bookmarks"}
        )
        imported = [
            merge(existing.get(profile["Guid"], {}), profile)
            for profile in portable.get("New Bookmarks", [])
        ]
        imported_ids = {profile.get("Guid") for profile in imported}
        restored["New Bookmarks"] = imported + [
            profile
            for profile in current["New Bookmarks"]
            if profile.get("Guid") not in imported_ids
        ]
        ids = {v: k for k, v in identities.items()}
        return restored, profile_ids(restored, ids, next_profile_id(ids))[0]


def equal_override(current, override):
    # JSON and the native plist can disagree in the last digits of a float.
    if isinstance(current, float) and isinstance(override, float):
        return math.isclose(current, override, rel_tol=1e-6, abs_tol=1e-8)
    return type(current) is type(override) and current == override


def next_profile_id(ids):
    return max(int(v.split("-")[1]) for v in ids.values()) + 1


def profile_ids(data, known, number):
    ids = {}
    for profile in data["New Bookmarks"]:
        guid = profile["Guid"]
        if guid in known:
            ids[guid] = known[guid]
        else:
            ids[guid] = f"profile-{number}"
            number += 1
    return ids, number


def signature(values):
    # iTerm loads dynamic profiles by local filename. Only native order is portable.
    if values:
        profiles = values["New Bookmarks"]
        native = [p for p in profiles if not p.get("Is Dynamic Profile")]
        dynamic = sorted(
            (p for p in profiles if p.get("Is Dynamic Profile")), key=lambda p: p["Guid"]
        )
        values = {**values, "New Bookmarks": native + dynamic}
    return digest(json.dumps(values, sort_keys=True))

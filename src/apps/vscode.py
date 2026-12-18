"""Copy VS Code defaults once, then export app preferences without changing the app."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path
from typing import Any, ClassVar

import json5

from .base import App, digest, fingerprint, write_if_changed
from .jsonc import Document, same


class VSCode(App):
    NAME = "vscode"
    DEFAULTS: ClassVar[dict] = {
        "shared": "config/vscode",
        "private": "~/.dotfiles_secret/vscode/settings.local.jsonc",
        "user": "~/Library/Application Support/Code/User",
        "extensions": "~/.vscode/extensions/extensions.json",
        "backups": ".private/backups/vscode",
        "cli": "/Applications/Visual Studio Code.app/Contents/Resources/app/bin/code",
        "extension_timeout_seconds": 600,
    }

    def __init__(self, setup):
        super().__init__(setup)
        self.PRIVATE = self.setup.path(self.CONFIG["private"])
        self.USER = self.setup.path(self.CONFIG["user"])
        self.EXTENSIONS = self.setup.path(self.CONFIG["extensions"])
        self.WATCH_PATHS = (self.USER, self.EXTENSIONS, self.SHARED, self.PRIVATE)
        self.inputs = (self.USER / "settings.json", self.USER / "keybindings.json", self.EXTENSIONS)
        self.public = tuple(
            self.SHARED / name
            for name in ("settings.jsonc", "extras.jsonc", "keybindings.json", "extensions.txt")
        )

        self.local = setup.state / "vscode"
        self.key_file = self.local / "private-keys.json"
        self.fallback = self.local / "settings.local.jsonc"
        self.local_bindings = self.local / "keybindings.local.json"

    def private_keys(self) -> set[str]:
        keys = set()
        if self.key_file.exists():
            saved = json.loads(self.key_file.read_text())
            if not isinstance(saved, list) or not all(isinstance(k, str) for k in saved):
                raise ValueError("Invalid VS Code private key list; export stopped.")
            keys.update(saved)
        for file in (self.PRIVATE, self.fallback):
            if file.exists():
                keys.update(self.read_jsonc(file))
        return keys

    def remember_keys(self, keys):
        if keys:
            write_if_changed(self.key_file, json.dumps(sorted(keys)) + "\n")

    def private_file(self) -> Path:
        if self.PRIVATE.parent.is_dir():
            return self.PRIVATE
        return self.fallback

    def snapshot(self):
        return {
            str(p): fingerprint(p)
            for p in (
                *self.public,
                self.PRIVATE,
                self.fallback,
                self.local_bindings,
            )
        }

    def copy_settings(self) -> None:
        before = self.snapshot()
        settings = self.read_jsonc(self.SHARED / "settings.jsonc")
        settings.update(self.read_jsonc(self.SHARED / "extras.jsonc"))
        private_file = self.private_file()
        private = self.read_jsonc(private_file) if private_file.exists() else {}
        self.remember_keys(self.private_keys())
        settings.update(private)
        settings["settingsSync.ignoredSettings"] = sorted(
            set(settings.get("settingsSync.ignoredSettings", [])) | set(private)
        )
        keybindings = (
            (self.SHARED / "keybindings.json")
            .read_text()
            .replace("${vscodeDir}", self.SHARED.as_uri())
        )
        self.write(
            self.USER / "settings.json", json.dumps(settings, indent=2, ensure_ascii=False) + "\n"
        )
        if self.local_bindings.exists():
            keybindings = (
                json.dumps(
                    json5.loads(keybindings) + json5.loads(self.local_bindings.read_text()),
                    indent=2,
                )
                + "\n"
            )
        self.write(
            self.USER / "keybindings.json",
            keybindings.replace("${vscodeDir}", self.SHARED.as_uri()),
        )
        requested = extension_ids(self.SHARED / "extensions.txt")
        code = shutil.which("code") or str(self.setup.path(self.CONFIG["cli"]))
        for extension in sorted(requested - self.read_installed_extensions()):
            subprocess.run(
                [code, "--install-extension", extension],
                check=True,
                timeout=self.CONFIG["extension_timeout_seconds"],
            )
        if requested - self.read_installed_extensions():
            raise RuntimeError("VS Code extension inventory did not reflect installation.")

        # Remember only what was actually imported, even if a clone arrives during setup.
        if self.snapshot() != before:
            raise RuntimeError("VS Code presets changed during installation. Review and retry.")
        self.record(before)

    def sync(self) -> None:
        inputs = [fingerprint(p) for p in self.inputs]
        before = self.snapshot()
        previous = self.previous()
        settings_file = self.USER / "settings.json"
        if not settings_file.exists() or not self.EXTENSIONS.exists():
            raise FileNotFoundError(
                "VS Code settings or extension inventory is missing; keeping exports."
            )
        settings_document = Document(settings_file.read_text())
        settings = settings_document.value
        if not isinstance(settings, dict):
            raise TypeError("VS Code settings must be an object.")
        installed = self.read_installed_extensions()
        bindings = self.USER / "keybindings.json"
        text = bindings.read_text() if bindings.exists() else "[]"
        text = text.replace(self.SHARED.as_uri(), "${vscodeDir}")
        bindings_document = Document(text)
        all_bindings = bindings_document.value
        if not isinstance(all_bindings, list):
            raise TypeError("VS Code keybindings must be an array.")
        keybindings, local_bindings = [], []
        for item in all_bindings:
            (local_bindings if self.local_data(item) else keybindings).append(item)
        private_file = self.private_file()
        local_keys = self.private_keys()
        local_keys.update(
            key
            for key, value in settings.items()
            if self.sensitive_key(key)
            or self.local_data(key)
            or self.local_data(value)
            or key.startswith(
                ("remote.SSH.", "terminal.integrated.env.", "http.proxy", "http.noProxy")
            )
        )
        public = {key: value for key, value in settings.items() if key not in local_keys}
        if "settingsSync.ignoredSettings" in public:
            public["settingsSync.ignoredSettings"] = [
                key for key in public["settingsSync.ignoredSettings"] if key not in local_keys
            ]

        def preset(name, empty):
            source = self.SHARED / name
            return Document(source.read_text() if source.exists() else empty)

        # App comments may contain secrets. Only the existing public presets
        # supply comments to public output, even for nested values.
        extras = preset("extras.jsonc", "{}")
        exports = {
            self.SHARED / "settings.jsonc": preset("settings.jsonc", "{}").render(
                {k: v for k, v in public.items() if k not in extras.value}
            ),
            self.SHARED / "extras.jsonc": extras.render(
                {k: v for k, v in public.items() if k in extras.value}
            ),
            self.SHARED / "keybindings.json": preset("keybindings.json", "[]").render(keybindings),
        }
        local_settings = {k: v for k, v in settings.items() if k in local_keys}
        if local_settings or private_file.exists():
            exports[private_file] = settings_document.render(local_settings)
        if local_bindings or self.local_bindings.exists():
            exports[self.local_bindings] = bindings_document.render(local_bindings)
        extensions_file = self.SHARED / "extensions.txt"
        if not extensions_file.exists() or extension_ids(extensions_file) != installed:
            exports[extensions_file] = (
                "# Exported from local VS Code.\n" + "\n".join(sorted(installed)) + "\n"
            )
        else:
            exports[extensions_file] = extensions_file.read_text()

        self.remember_keys(local_keys)
        # Compare every output before publishing any part of the split. An older install
        # without fingerprints must first converge. Adoption may replace public presets.
        if (
            self.private_file() != private_file
            or self.snapshot() != before
            or inputs != [fingerprint(p) for p in self.inputs]
        ):
            raise RuntimeError("VS Code files changed during export. Retry.")
        for path, content in exports.items():
            current = before[str(path)]
            if current == digest(content):
                continue
            if not previous and not self.marker.exists():
                continue
            if str(path) in previous and current == previous[str(path)]:
                continue
            if path == private_file and current and same(self.read_jsonc(path), local_settings):
                exports[path] = path.read_text()
                continue
            raise RuntimeError(
                f"VS Code preset changed: {path}. Reconcile it with the app before exporting."
            )
        for path, content in exports.items():
            if fingerprint(path) != before[str(path)]:
                raise RuntimeError("VS Code preset changed while publishing. Retry.")
            write_if_changed(path, content)
            before[str(path)] = digest(content)
        self.record(before)

    def read_jsonc(self, file: Path) -> dict[str, Any]:
        try:
            return json5.loads(file.read_text(), allow_duplicate_keys=False)
        except ValueError:
            raise ValueError(
                "Invalid JSONC configuration; existing exports were not replaced."
            ) from None

    def read_installed_extensions(self) -> set[str]:
        return (
            {entry["identifier"]["id"].lower() for entry in json.loads(self.EXTENSIONS.read_text())}
            if self.EXTENSIONS.exists()
            else set()
        )


def extension_ids(path):
    return {
        line.strip().lower()
        for line in path.read_text().splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    }

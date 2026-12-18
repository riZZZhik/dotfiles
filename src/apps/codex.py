"""Synchronize portable Codex settings while keeping excluded fields local."""

import sys
from collections.abc import Mapping
from fnmatch import fnmatchcase
from typing import ClassVar

import tomlkit

from .base import App, write_if_changed

MISSING = object()


def merge(base, local, shared, prefix=(), initial=False):
    if local == shared:
        return local
    if not initial and local == base:
        return shared
    if not initial and shared == base:
        return local
    # A concurrent edit cannot survive deletion as a partial server.
    if (
        len(prefix) == 2
        and prefix[0] == "mcp_servers"
        and base is not MISSING
        and (local is MISSING or shared is MISSING)
    ):
        raise ValueError(f"Conflicting Codex setting: {'.'.join(prefix)}")
    values = (base, local, shared)
    if all(v is MISSING or isinstance(v, Mapping) for v in values):
        base, local, shared = ({} if v is MISSING else v for v in values)
        result = {}
        for key in sorted(base.keys() | local.keys() | shared.keys()):
            value = merge(
                base.get(key, MISSING),
                local.get(key, MISSING),
                shared.get(key, MISSING),
                (*prefix, key),
                initial,
            )
            if value is not MISSING:
                result[key] = value
        return result
    if initial:
        return shared if local is MISSING else local
    raise ValueError(f"Conflicting Codex setting: {'.'.join(prefix)}")


class Codex(App):
    NAME = "codex"
    DEFAULTS: ClassVar[dict] = {
        "shared": "config/codex/config.toml",
        "private": "~/.dotfiles_secret/codex/mcp.toml",
        "destination": "~/.codex/config.toml",
        "backups": ".private/backups/codex",
        "baseline": "~/.local/state/dotfiles/codex/baseline.toml",
    }

    def excluded(self, keys, value):
        if len(keys) == 2 and keys[0] == "mcp_servers":
            # A server is one transport definition. Stripping a local launcher
            # while sharing its other fields creates an invalid MCP entry.
            if not isinstance(value, Mapping) or "command" in value:
                return True
            url = value.get("url")
            if not isinstance(url, str) or not url.strip() or self.excluded((*keys, "url"), url):
                return True
        return any(
            len(rule) <= len(keys)
            and all(fnmatchcase(key, pattern) for key, pattern in zip(keys, rule))
            for rule in self.CONFIG["local_only"]
        )

    def portable(self, data, prefix=()):
        result = {}
        for key, value in data.items():
            keys = (*prefix, key)
            if not self.excluded(keys, value):
                if isinstance(value, Mapping):
                    value = self.portable(value, keys)
                    if not value:
                        continue
                result[key] = value
        return result

    def update(self, document, values, preserve_local=False, prefix=()):
        for key in list(document):
            keys = (*prefix, key)
            if preserve_local and self.excluded(keys, document[key]):
                continue
            if key not in values:
                if (
                    preserve_local
                    and isinstance(document[key], Mapping)
                    and prefix != ("mcp_servers",)
                ):
                    self.update(document[key], {}, True, keys)
                    if document[key]:
                        continue
                del document[key]
        for key, value in values.items():
            keys = (*prefix, key)
            if preserve_local and key in document and self.excluded(keys, document[key]):
                raise ValueError(f"Cannot replace local configuration: {'.'.join(keys)}")
            if isinstance(value, Mapping) and isinstance(document.get(key), Mapping):
                self.update(document[key], value, preserve_local, (*prefix, key))
            elif key not in document or document[key] != value:
                if (
                    preserve_local
                    and isinstance(document.get(key), Mapping)
                    and self.portable(document[key], (*prefix, key)) != document[key]
                ):
                    raise ValueError(f"Cannot replace table containing local fields: {key}")
                document[key] = value

    def copy_settings(self) -> None:
        self.sync(export=False)

    def adopt_settings(self) -> None:
        destination = self.setup.path(self.CONFIG["destination"])
        if not destination.exists():
            raise FileNotFoundError(
                "Codex has no settings yet; export will retry after first setup."
            )
        self.sync(adopt=True)

    def sync(self, *, adopt=False, export=True):
        if "local_only" not in self.CONFIG:
            raise ValueError("Restore setup-codex.settings.codex.local_only before syncing Codex.")
        destination = self.setup.path(self.CONFIG["destination"])
        baseline = self.setup.path(self.CONFIG["baseline"])
        files = (destination, self.SHARED, baseline, self.PRIVATE)
        if any(p.is_symlink() for p in files):
            raise ValueError("Codex sync files must not be symlinks.")
        originals = [p.read_text() if p.exists() else None for p in files]
        if originals[2] is not None:
            missing = [str(p) for p, text in zip(files[:2], originals[:2]) if text is None]
            if missing:
                raise FileNotFoundError(
                    "Codex sync stopped: restore missing configuration file(s): "
                    + ", ".join(missing)
                    + ". To remove preferences intentionally, edit keys in the existing file."
                )
        local, shared, base, private = [tomlkit.parse(text or "") for text in originals]
        if base.pop("_dotfiles_private_mcp", False) and originals[3] is None:
            raise FileNotFoundError(f"Restore missing private MCP settings: {self.PRIVATE}")
        private_servers = private.get("mcp_servers", {})
        if private.keys() - {"mcp_servers"} or not isinstance(private_servers, Mapping):
            raise ValueError("Private Codex settings must contain only MCP server tables.")
        if self.portable(private).get("mcp_servers", {}) != private_servers:
            raise ValueError("Private MCP servers must be HTTP definitions without local fields.")
        repo = self.portable(shared)
        if private_servers:
            repo.setdefault("mcp_servers", {}).update(private_servers)
        current = self.portable(local)
        if adopt:
            values = current
        else:
            values = merge(self.portable(base), current, repo, initial=originals[2] is None)
            for name, server in values.get("mcp_servers", {}).items():
                current_server = local.get("mcp_servers", {}).get(name, {})
                if (
                    isinstance(current_server, Mapping)
                    and current_server.get("url") != server.get("url")
                    and any(
                        key in current_server
                        for key in (
                            "http_headers",
                            "http_headers_helper",
                            "bearer_token",
                            "bearer_token_env_var",
                            "env_http_headers",
                        )
                    )
                ):
                    raise ValueError(
                        f"Review local authentication before changing mcp_servers.{name}.url"
                    )
            self.update(local, values, preserve_local=True)
            workspace = self.CONFIG.get("projectless_workspace_root")
            if not export and sys.platform == "darwin" and workspace:
                desktop = local.setdefault("desktop", {})
                if "projectlessWorkspaceRoot" not in desktop:
                    directory = self.setup.path(workspace)
                    directory.mkdir(parents=True, exist_ok=True)
                    local["desktop"]["projectlessWorkspaceRoot"] = str(directory)

        if export:
            self.export(values, shared, private, private_servers, adopt)
        if any((p.read_text() if p.exists() else None) != old for p, old in zip(files, originals)):
            raise RuntimeError("Codex settings changed during sync; retry after edits finish.")
        if not adopt:
            self.write(destination, tomlkit.dumps(local))
        if export:
            if originals[3] is not None:
                self.write(self.PRIVATE, tomlkit.dumps(private))
            self.write(self.SHARED, tomlkit.dumps(shared))
        else:
            # Only repository values have been imported. Local overrides still
            # need to be exported when the user eventually enables sync.
            values = repo
        # A missing private file must not look like deletion of all its servers.
        if private.get("mcp_servers"):
            values = {**values, "_dotfiles_private_mcp": True}
        write_if_changed(baseline, tomlkit.dumps(values))

    def export(self, values, shared, private, private_servers, adopt):
        public = dict(values)
        servers = public.pop("mcp_servers", {})
        shared_servers = {k: v for k, v in servers.items() if k not in private_servers}
        if shared_servers:
            public["mcp_servers"] = shared_servers
        self.update(shared, public)
        if private_servers:
            # Adoption exports local settings without deleting private presets
            # that have not yet been installed on this machine.
            work = dict(private_servers) if adopt else {}
            work.update({k: v for k, v in servers.items() if k in private_servers})
            self.update(private, {"mcp_servers": work} if work else {})

    def __init__(self, setup):
        super().__init__(setup)
        self.PRIVATE = self.setup.path(self.CONFIG["private"])
        self.WATCH_PATHS = (self.SHARED, self.setup.path(self.CONFIG["destination"]), self.PRIVATE)

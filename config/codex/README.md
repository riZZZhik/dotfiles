# Codex

- [config.toml](config.toml) syncs both ways with `~/.codex/config.toml`.
- [AGENTS.md](AGENTS.md) links to `~/.codex/AGENTS.md`.
- [keybindings.json](keybindings.json) links to `~/.codex/keybindings.json` on macOS.

## MCP servers

New HTTP servers sync to [config.toml](config.toml) by default. To make
a server private, copy its entire `[mcp_servers.name]` block, including tool
tables, to `~/.dotfiles_secret/codex/mcp.toml`. Sync removes the public copy
and routes edits by server name. Copy before deleting so the watcher never
sees a deletion. Check the public diff before committing.

Removing a server from its owning file deletes it locally on sync, including
its auth settings. If a previously populated private file disappears, restore
it to resume Codex sync.

STDIO servers and fields listed in `settings.codex.local_only` (including HTTP
headers and auth helpers) stay local. Keep credentials out of URLs and review
diffs before committing.

## Sync behavior

Local values win on first sync. Later edits and deletions propagate both ways;
conflicts stop sync until both files agree on the conflicting values.

The sync baseline is `~/.local/state/dotfiles/codex/baseline.toml`;
backups are in the checkout's `.private/backups/codex/`.

# riZZZhik's dotfiles

Personal macOS and Ubuntu/WSL setup. Edit apps normally, review changes in Git
and commit them yourself.

## Setup

```sh
git clone https://github.com/riZZZhik/dotfiles.git ~/.dotfiles
cd ~/.dotfiles
# Review the package lists and config/setup.yaml first.
./install
```

- **macOS** — If Command Line Tools setup opens, finish it and rerun. For an
  initial iTerm import, open iTerm once, quit it normally and run the installer
  from another terminal.
- **Ubuntu/WSL** — Keep the checkout in the Linux filesystem. Desktop apps and
  macOS settings are skipped. Run `exec zsh -l` after installation. Codex sync
  runs manually.
- **Private settings** — Clone into `~/.dotfiles_secret` and run its `./install`
  after public setup. Clone before the first public install if you want VS Code
  to import private settings automatically.

### Choosing software and presets

Edit [config/setup.yaml](config/setup.yaml) before running `./install`.
For example, if you already have Codex, comment out the `apps` section of
`setup-codex`. Keep its `settings` section for workspace and privacy rules.
Removing packages leaves installed copies alone.

| Target | macOS | Ubuntu |
| --- | --- | --- |
| `setup-terminal` | CLI tools, iTerm and fonts | CLI tools |
| `setup-development` | direnv, Neovim, tmux, Docker, VS Code and duti | direnv, Neovim and tmux |
| `setup-codex` | Codex | Codex |
| `setup-desktop` | Desktop and App Store apps | — |
| `setup-macos` | Touch ID and system preferences | — |

On macOS the installer combines `brew`, `cask` and `mas` entries into one
temporary Brewfile. Ubuntu uses `apt` and `release`. You can edit individual
entries or comment out an entire `apps` section on either platform.

Presets and sync are independent of package selection. The `home` preset
needs Sheldon and Zsh. VS Code file associations need duti.
To keep your existing app settings but start
exporting them, set `copy_settings: []` and select the apps in `sync.apps`.
Initial adoption can replace supplied presets with local values.

| Setting | Effect |
| --- | --- |
| `copy_settings` | Select `home` for links and plugins, `macos` for system preferences and Touch ID, or `codex`, `vscode`, `iterm` for app presets. |
| `sync.apps` | Select apps for manual sync and macOS automatic sync. |
| `sync.enabled` | Set to `false` and run `./install apply` to stop exports and unload the agent. |
| `setup-*.settings` | Configure Codex exclusions and workspace, VS Code file associations and macOS defaults in their respective targets. |

Optional user Python libraries go in the `global` group in
[pyproject.toml](pyproject.toml). A nonempty group sets up the version in
`.python-version` as the user-default Python and installs those libraries outside
`.venv`. The `installer` group belongs to the checkout's isolated runtime.

## Commands

| Command | Effect |
| --- | --- |
| `./install` | Bootstrap the runtime, install software, link files, initialize selected presets once and set up sync. |
| `./install apply` | Relink presets, apply pending iTerm changes, sync and refresh the installed agent without installing packages. |
| `./install sync` | Run the same app sync as the background agent. |
| `./install update` | Upgrade Homebrew or apt packages and Sheldon plugins. Release-managed binaries are left alone. |
| `./install link SOURCE [DESTINATION]` | Link a tree or a file with an explicit home-relative destination. |
| `./install detach` | Stop the owned agent and replace managed links from both checkouts with local copies. |
| `./install fork` | Create a GitHub fork and switch `origin` without pushing. |

Run install first to create `.venv`. Successful install and update clean package
caches. The Zsh shortcut `gud` switches to the default branch, updates it and
**force-deletes** the previous local branch. Confirm the merge yourself, including
after a squash merge. It does not check for unmerged commits.

## App changes and recovery

- **Codex** merges in both directions. See [Codex configuration](config/codex/README.md)
  for conflict handling, private MCP servers and authentication.
- **VS Code** imports presets and missing extensions once. Use Settings Sync
  between devices. Later exports leave the app untouched. If a pulled preset
  differs from the app, let Settings Sync catch up or reconcile the files
  yourself. This also applies when a private checkout arrives after initial
  setup. Add any new private keys to VS Code's own `settingsSync.ignoredSettings`
  before entering private values. Export filtering is separate from cloud sync.
- **iTerm** exports portable preferences, including new fields and JSON dynamic
  profiles. To import a pull, include `iterm` in `copy_settings`, quit iTerm
  normally and run `./install apply`.
  Sync never quits iTerm. Disable its custom preferences folder before importing.
  Commands, host bindings and machine paths stay local. Profile IDs persist across
  reordering and renaming. Dynamic profiles stay in their own files. Import backs
  up and verifies changes. Ambiguous profile matches and deletions that cannot
  safely round-trip require local review.

On macOS, install and apply publish a copy of the sync code to
`~/.local/state/dotfiles/sync.pyz`. The agent watches app files and presets.
Run apply after editing code or changing the app selection. Manual and automatic
runs share a lock. A failure pauses the affected app while the rest continue.
Check `~/.local/state/dotfiles/sync.log` or run `./install sync` for diagnostics.

Local fingerprints protect pending preset changes. If an app and preset both
changed, make the two versions agree or restore the unchanged side and retry.
The first run after upgrading also stops on differences it cannot attribute.
A failed initial import requires a successful `./install` before exports begin.

VS Code exports retain preset comments and omit new app comments from public
files. Private values go to the private checkout or the local state directory
under `vscode/`. Machine-specific shortcuts stay local. Private key names persist
in `vscode/private-keys.json`. To share one again, remove it from both private
settings files and that list while sync is stopped. Automatic exclusions still
apply. Review both repositories before committing, especially new app settings.

Backups live under the checkout's ignored `.private/backups/`. Correct links are
kept. Other symlinks are replaced without copying their targets. Run detach
separately from sync or edits. Before deleting a checkout, check for remaining
links outside managed home paths.

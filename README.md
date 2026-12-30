# termremind

A lightweight, cross-platform **terminal todo & desktop reminder app** with zero required dependencies and optional **Markdown / Obsidian checklist sync**.

Works on **Linux**, **macOS**, and **Windows** — no cloud account, no daemon eating RAM, no vendor lock-in.

## Features

- **Fast CLI & interactive TUI** — manage tasks from the shell or in a split-pane terminal UI (`curses`).
- **Real OS desktop notifications**
  - **Linux:** `notify-send` + `systemd --user` timers (`Persistent=true` catches up after sleep)
  - **Windows:** native PowerShell toast notifications (with balloon fallback) + Windows Task Scheduler (`schtasks`)
  - **macOS:** `osascript` notifications + `launchd` LaunchAgents
- **Flexible reminders** — relative (`--in 45m`, `--in 1h30m`), clock time (`--time 21:00`), or date/time (`--at "tomorrow 09:00"`, `--at "2027-01-15 18:30"`).
- **Recurring reminders** — `--repeat daily`, `weekdays`, or `weekly`.
- **Priorities, tags, notes, search & export** — export your tasks to Markdown or JSON anytime.
- **Optional Markdown / Obsidian sync** — run `termremind link path/to/file.md` to view and check off top-level `- [ ]` items directly in any Markdown file.
- **Zero mandatory dependencies** — pure Python standard library (`rich` and `windows-curses` are optional enhancements).
- **Safe by default** — atomic file writes and safe argument/env passing (no `shell=True`, XML-escaped Windows toasts).

---

## Install

Requires **Python 3.10+**.

### From GitHub (recommended with `pipx` or `pip`)

```bash
# Minimal (zero dependencies)
pip install "git+https://github.com/scrxtch12418/termremind.git"

# With colored tables/panels (rich) + Windows TUI support (windows-curses)
pip install "termremind[full] @ git+https://github.com/scrxtch12418/termremind.git"
```

### Local editable install (for hacking on it)

```bash
git clone https://github.com/scrxtch12418/termremind.git
cd termremind
pip install -e ".[full,dev]"
pytest
```

> **Windows note:** If you want the interactive TUI on Windows, install `windows-curses` (`pip install ".[windows]"` or `pip install ".[full]"`). All CLI commands and desktop notifications work without it.

---

## Quick Start

```bash
# 1. Verify desktop notifications work on your system
termremind notify --test

# 2. Enable background reminders (daily digest at 21:00 + 1-min due check)
termremind install-timer --time 21:00

# 3. Add a few tasks & reminders
termremind add "Finish lab report" --priority high -t school --at "tomorrow 18:00"
termremind add "Stretch break" --in 45m
termremind add "Review notes" --time 21:00 --repeat weekdays

# 4. Check today's view or open the interactive TUI
termremind today
termremind
```

---

## CLI Reference

| Command | Description |
|---|---|
| `termremind` / `termremind tui` | Launch interactive split-pane terminal UI |
| `termremind today` | Show overdue, due-today, and high-priority items |
| `termremind list [--pending\|--done\|--overdue] [--tag TAG] [--priority P]` | List tasks (and linked Markdown checklist items) |
| `termremind add "text" [--in 30m \| --time 21:00 \| --at "..."] [--repeat daily\|weekdays\|weekly] [-p low\|normal\|high] [-t tag1,tag2] [--note "..."]` | Add a task or reminder |
| `termremind done <id \| mN>` | Complete a task (recurring tasks advance to the next occurrence) or Markdown item |
| `termremind undo <id \| mN>` | Mark a task or Markdown item pending again |
| `termremind edit <id> [--text ...] [--at ... \| --clear-due] [-p ...] [-t ...] [--repeat ...]` | Edit an existing task |
| `termremind rm <id>` | Delete a task |
| `termremind clear-done` | Remove all completed tasks |
| `termremind search <query>` | Search text, notes, and tags |
| `termremind export [--format markdown\|json] [--out file]` | Export tasks |
| `termremind notify [--daily \| --test]` | Send due reminders (used automatically by the OS scheduler) |
| `termremind link <file.md>` / `unlink` | Sync any Markdown / Obsidian `- [ ]` checklist |
| `termremind install-timer [--time HH:MM]` | Install OS background reminder timers |
| `termremind remove-timer` | Stop and remove OS background reminder timers |
| `termremind status` | Show config and background timer status |

---

## Interactive TUI Controls

| Key | Action |
|---|---|
| `j` / `k` or `↑` / `↓` | Move selection |
| `Space` / `Enter` | Toggle done / undone |
| `a` | Add a new task (with optional due time, priority, tags) |
| `d` | Delete selected task |
| `Tab` | Switch tabs (`Pending` · `All Tasks` · `Linked MD`) |
| `f` | Cycle filter (`all` · `pending` · `done`) |
| `n` | Send a desktop notification for the selected item |
| `q` / `Esc` | Quit |

---

## Optional: Sync with Obsidian / Markdown

Link any Markdown file containing top-level `- [ ]` / `- [x]` checkboxes:

```bash
termremind link ~/notes/roadmap.md
termremind today          # shows next unchecked item under your tasks
termremind done m1        # checks off item #1 directly inside roadmap.md
```

Your file formatting and headings are preserved verbatim, and writes are atomic. Run `termremind unlink` anytime to disconnect it.

---

## Data Locations

- **Linux:** `$XDG_DATA_HOME/termremind/` (default `~/.local/share/termremind/`)
- **macOS:** `~/Library/Application Support/termremind/`
- **Windows:** `%APPDATA%\termremind\`

Override with the `TERMREMIND_HOME` environment variable.

---

## Uninstalling Timers

```bash
termremind remove-timer
```

- **Linux:** removes `termremind-*.{service,timer}` from `~/.config/systemd/user/`
- **Windows:** deletes `TermRemindDaily` and `TermRemindCheck` from Task Scheduler
- **macOS:** unloads and removes `io.termremind.*.plist` from `~/Library/LaunchAgents/`

---

## Contributing

Issues and PRs are welcome! To contribute:

1. Fork the repo and create a feature branch.
2. Run `pytest` before opening a PR.
3. Keep runtime dependencies optional — core features should stay pure Python stdlib.

## License

[MIT](LICENSE)

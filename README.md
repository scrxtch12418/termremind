# termremind

A lightweight, cross-platform **terminal todo, calendar & desktop reminder app** with zero required dependencies and optional **Markdown / Obsidian checklist sync**.

Works on **Linux**, **macOS**, and **Windows** — no cloud account, no daemon eating RAM, no vendor lock-in.

## Features

- **Fast CLI & interactive TUI** — unified views for **Pending**, **Completed**, **Calendar**, and **All**.
- **Built-in month calendar** — view day-specific tasks and projected recurring schedules right in the terminal (`termremind cal`).
- **Real OS desktop notifications**
  - **Linux:** `notify-send` + `systemd --user` timers (`Persistent=true` catches up after sleep)
  - **Windows:** native PowerShell toast notifications (with balloon fallback) + Windows Task Scheduler (`schtasks`)
  - **macOS:** `osascript` notifications + `launchd` LaunchAgents
- **Flexible reminders & recurrences** — `--in 45m`, `--time 21:00`, `--at "tomorrow 09:00"`, `--repeat daily|weekdays|weekly|biweekly|monthly|yearly`, or custom weekdays via `--days mon,wed,fri`.
- **Completed & remaining tracker** — see everything you've finished alongside what's left (`termremind completed`).
- **Priorities, tags, notes, search & export** — export tasks to Markdown or JSON anytime.
- **Seamless Markdown / Obsidian sync** — run `termremind link path/to/file.md` to pull any `- [ ]` checklist right into your unified task list (no ugly import badges!).
- **Zero mandatory dependencies** — pure Python standard library (`rich` and `windows-curses` are optional enhancements).
- **Safe by default** — atomic file writes and safe argument/env passing (no `shell=True`, XML-escaped Windows toasts).

---

## Install

Requires **Python 3.10+**.

### From GitHub

```bash
# Minimal (zero dependencies)
pip install "git+https://github.com/scrxtch12418/termremind.git"

# With colored tables/panels (rich) + Windows TUI support (windows-curses)
pip install "termremind[full] @ git+https://github.com/scrxtch12418/termremind.git"
```

### Local editable install

```bash
git clone https://github.com/scrxtch12418/termremind.git
cd termremind
pip install -e ".[full,dev]"
pytest
```

> **Windows note:** Install `windows-curses` (`pip install ".[windows]"` or `pip install ".[full]"`) for the interactive TUI. All CLI commands and desktop notifications work without it.

---

## Quick Start

```bash
# 1. Test desktop notifications
termremind notify --test

# 2. Enable background reminders (daily digest at 21:00 + 1-min due check)
termremind install-timer --time 21:00

# 3. Add day-specific and recurring tasks
termremind add "Pay rent" --at "2027-01-31 09:00" --repeat monthly
termremind add "Workout" --time 07:00 --days mon,wed,fri
termremind add "Stretch break" --in 45m
termremind add "Finish lab report" -p high -t school --at "tomorrow 18:00"

# 4. Explore your views
termremind today
termremind cal
termremind completed
termremind
```

---

## CLI Reference

| Command | Description |
|---|---|
| `termremind` / `termremind tui` | Launch interactive terminal UI (`Pending` · `Completed` · `Calendar` · `All`) |
| `termremind today` | Show overdue, due-today, high-priority, and next-up items |
| `termremind completed [--all]` | Show completed items alongside everything still to do |
| `termremind cal [--month YYYY-MM \| --day YYYY-MM-DD \| --next]` | Month calendar grid with projected recurring tasks |
| `termremind list [--pending\|--done\|--overdue] [--tag TAG] [--priority P]` | List all tasks |
| `termremind add "text" [--in 30m \| --time 21:00 \| --at "..."] [--repeat ...] [--days mon,wed,fri] [-p ...] [-t ...] [--note "..."]` | Add a task or reminder |
| `termremind done <id \| next \| mN>` | Complete a task (recurring tasks advance automatically) or next linked checklist item |
| `termremind undo <id \| mN>` | Reopen a completed task |
| `termremind edit <id> [--text ...] [--at ... \| --clear-due] [--repeat ...] [--days ...] [-p ...] [-t ...]` | Edit an existing task |
| `termremind rm <id>` | Delete a task |
| `termremind clear-done` | Remove all completed tasks |
| `termremind search <query>` | Search text, notes, and tags |
| `termremind export [--format markdown\|json] [--out file]` | Export tasks |
| `termremind notify [--daily \| --test]` | Send due reminders (used automatically by the OS scheduler) |
| `termremind link <file.md>` / `unlink` | Sync any Markdown / Obsidian `- [ ]` checklist seamlessly |
| `termremind install-timer [--time HH:MM]` | Install OS background reminder timers |
| `termremind remove-timer` | Stop and remove OS background reminder timers |
| `termremind status` | Show config and background timer status |

---

## Interactive TUI Controls

**List views (`Pending` · `Completed` · `All`):**
- `j` / `k` or `↑` / `↓` — move selection
- `Space` / `Enter` — toggle done / undone (auto-advances recurring tasks)
- `a` — add a new task (supports due time, repeats, custom weekdays, priority, tags)
- `d` — delete selected task
- `Tab` — switch tabs
- `n` — send a desktop notification for the selected item
- `q` / `Esc` — quit

**Calendar view:**
- `h` / `l` or `←` / `→` — previous / next day
- `j` / `k` or `↑` / `↓` — previous / next week
- `[` / `]` — previous / next month
- `t` — jump to today
- `a` — add a task pre-filled for the selected date

---

## Optional: Sync with Obsidian / Markdown

```bash
termremind link ~/notes/roadmap.md
termremind today          # shows your next unchecked item seamlessly
termremind completed      # shows completed + remaining across everything
```

Checklist items integrate straight into `Pending`, `Completed`, `All`, and `Today` with no import badges, and your file formatting is preserved verbatim via atomic writes.

---

## Data Locations

- **Linux:** `$XDG_DATA_HOME/termremind/` (default `~/.local/share/termremind/`)
- **macOS:** `~/Library/Application Support/termremind/`
- **Windows:** `%APPDATA%\termremind\`

Override with `TERMREMIND_HOME`.

## Contributing

Issues and PRs are welcome! Run `pytest` before opening a PR, and keep runtime dependencies optional so core features stay pure Python stdlib.

## License

[MIT](LICENSE)

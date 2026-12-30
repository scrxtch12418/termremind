"""Command-line interface for termremind."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Optional

from . import __version__
from .models import (
    PRIORITIES,
    RECURRENCES,
    Task,
    format_dt,
    next_occurrence,
    normalize_tags,
    now_local,
    parse_due_spec,
    progress_bar,
    strip_markdown,
)
from .notifier import send_notification
from .scheduler import install_timer, remove_timer, timer_status
from .storage import (
    get_linked_markdown_path,
    load_config,
    load_tasks,
    parse_markdown_checklist,
    save_config,
    save_tasks,
    set_markdown_item_done,
)
from .tui import launch_tui

try:
    from rich import box
    from rich.console import Console
    from rich.panel import Panel
    from rich.table import Table
    from rich.text import Text
    HAS_RICH = True
except ImportError:
    HAS_RICH = False


def _next_id(tasks: list[Task]) -> int:
    return max((t.id for t in tasks), default=0) + 1


def _find_task(tasks: list[Task], tid: int) -> Optional[Task]:
    return next((t for t in tasks if t.id == tid), None)


def _format_tags(tags: list[str]) -> str:
    return " ".join(f"#{t}" for t in tags) if tags else ""


def _render_tasks_plain(tasks: list[Task], header: str) -> None:
    print(header)
    if not tasks:
        print("  (no tasks)")
        return
    for t in tasks:
        mark = "x" if t.done else " "
        due = f" @ {t.due_at}" if t.due_at else ""
        rep = f" [{t.repeat}]" if t.repeat else ""
        tags = f" {_format_tags(t.tags)}" if t.tags else ""
        pri = " [!]" if t.priority == "high" else (" [~]" if t.priority == "low" else "")
        overdue = " (OVERDUE)" if t.is_overdue() else ""
        print(f"  [{mark}] #{t.id}{pri} {t.text}{due}{rep}{overdue}{tags}")


def _cmd_tui(_args: argparse.Namespace) -> int:
    return launch_tui()


def _cmd_add(args: argparse.Namespace) -> int:
    due_at = parse_due_spec(at=args.at, in_dur=args.in_dur, time_only=args.time)
    if args.repeat and not due_at:
        raise ValueError("--repeat requires a due time (--time, --in, or --at).")

    tasks = load_tasks()
    task = Task(
        id=_next_id(tasks),
        text=args.text.strip(),
        priority=args.priority,
        tags=normalize_tags(args.tag),
        note=args.note or "",
        due_at=due_at,
        repeat=args.repeat,
    )
    tasks.append(task)
    save_tasks(tasks)

    parts = [f"Added #{task.id}: {task.text}"]
    if due_at:
        parts.append(f"(reminder {due_at}" + (f", repeats {task.repeat}" if task.repeat else "") + ")")
    print(" ".join(parts))
    return 0


def _cmd_list(args: argparse.Namespace) -> int:
    all_tasks = load_tasks()
    tasks = list(all_tasks)
    if args.pending:
        tasks = [t for t in tasks if not t.done]
    elif args.done:
        tasks = [t for t in tasks if t.done]
    if args.overdue:
        tasks = [t for t in tasks if t.is_overdue()]
    if args.tag:
        want = args.tag.strip().lstrip("#").lower()
        tasks = [t for t in tasks if want in t.tags]
    if args.priority:
        tasks = [t for t in tasks if t.priority == args.priority]

    done_count = sum(1 for t in all_tasks if t.done)
    bar = progress_bar(done_count, len(all_tasks), width=18)

    if HAS_RICH:
        console = Console()
        tbl = Table(title=f"Tasks {bar}", header_style="bold cyan")
        tbl.add_column("ID", width=5, justify="right")
        tbl.add_column("St", width=3, justify="center")
        tbl.add_column("Pri", width=6)
        tbl.add_column("Task")
        tbl.add_column("Tags", width=16)
        tbl.add_column("Due / Repeat", width=22)

        for t in tasks:
            mark = "[green]OK[/green]" if t.done else "[dim]..[/dim]"
            pri_col = {"high": "[red]high[/red]", "normal": "normal", "low": "[dim]low[/dim]"}[t.priority]
            text = f"[dim strike]{t.text}[/dim strike]" if t.done else t.text
            due = t.due_at or "-"
            if t.repeat:
                due += f" ({t.repeat})"
            if t.is_overdue():
                due = f"[bold red]{due} DUE[/bold red]"
            tbl.add_row(f"#{t.id}", mark, pri_col, text, _format_tags(t.tags) or "-", due)
        console.print(tbl)
    else:
        _render_tasks_plain(tasks, f"Tasks {bar}")

    md_path = get_linked_markdown_path()
    if md_path is not None and not args.no_md:
        items, _ = parse_markdown_checklist(md_path)
        if args.pending:
            items = [i for i in items if not i.done]
        elif args.done:
            items = [i for i in items if i.done]
        if items:
            print(f"\nLinked Markdown ({md_path.name}):")
            for i in items:
                mark = "x" if i.done else " "
                print(f"  [{mark}] m{i.index} {strip_markdown(i.title)}")
    return 0


def _format_detail_rich(detail: str) -> "Text":
    cleaned = strip_markdown(detail)
    t = Text("  • ", style="cyan")
    if ":" in cleaned:
        label, rest = cleaned.split(":", 1)
        if len(label) <= 22:
            t.append(f"{label}:", style="bold white")
            t.append(rest, style="white")
            return t
    t.append(cleaned, style="white")
    return t


def _split_md_title(raw_title: str) -> tuple[str, str]:
    """Extract optional trailing *(duration/meta)* tag from a Markdown checklist title."""
    import re
    m = re.match(r"^(.*?)\s*\*\(([^)]+)\)\*\s*$", raw_title.strip())
    if m:
        return strip_markdown(m.group(1)), m.group(2).strip()
    return strip_markdown(raw_title), ""


def _cmd_today(_args: argparse.Namespace) -> int:
    tasks = load_tasks()
    now = now_local()
    overdue = [t for t in tasks if t.is_overdue(now)]
    due_today = [t for t in tasks if t.is_due_today(now) and not t.is_overdue(now)]
    high_pri = [t for t in tasks if not t.done and t.priority == "high" and t not in overdue and t not in due_today]
    other_pending = [
        t for t in tasks
        if not t.done and t not in overdue and t not in due_today and t not in high_pri
    ]
    done_count = sum(1 for t in tasks if t.done)

    md_path = get_linked_markdown_path()
    md_items = []
    md_done = 0
    md_next = None
    if md_path is not None:
        md_items, _ = parse_markdown_checklist(md_path)
        md_done = sum(1 for i in md_items if i.done)
        md_next = next((i for i in md_items if not i.done), None)

    has_task_sections = bool(overdue or due_today or high_pri)

    if HAS_RICH:
        console = Console()
        date_str = now.strftime("%a, %b %d")
        header = Text()
        header.append("termremind", style="bold green")
        header.append("  ·  ", style="dim")
        header.append(date_str, style="bold white")
        if tasks:
            header.append("  ·  ", style="dim")
            header.append(f"Tasks {progress_bar(done_count, len(tasks), width=8)}", style="cyan")
        if md_items and md_path is not None:
            header.append("  ·  ", style="dim")
            header.append(f"{md_path.stem} {progress_bar(md_done, len(md_items), width=8)}", style="green")
        console.print()
        console.print(header)
        console.print()

        if has_task_sections:
            groups: list[tuple[str, str, list[Task]]] = []
            if overdue:
                groups.append(("OVERDUE", "red", overdue))
            if due_today:
                groups.append(("DUE TODAY", "yellow", due_today))
            if high_pri:
                groups.append(("HIGH PRIORITY", "magenta", high_pri))

            body = Table.grid(expand=True, padding=(0, 1))
            body.add_column("ID", style="dim", justify="right", width=4, no_wrap=True)
            body.add_column("Task", ratio=1)
            body.add_column("Meta", justify="right", no_wrap=True)

            for g_idx, (label, style, group) in enumerate(groups):
                if g_idx > 0:
                    body.add_row("", "", "")
                body.add_row(Text("•", style=f"bold {style}"), Text(label, style=f"bold {style}"), "")
                for t in group:
                    meta_parts: list[str] = []
                    if t.tags:
                        meta_parts.append(_format_tags(t.tags))
                    if t.due_at:
                        meta_parts.append(t.due_at)
                    body.add_row(f"#{t.id}", t.text, Text("  ".join(meta_parts), style=style if style == "red" else "dim"))

            console.print(
                Panel(
                    body,
                    title="[bold]Today's Tasks[/bold]",
                    title_align="left",
                    box=box.ROUNDED,
                    border_style="red" if overdue else ("yellow" if due_today else "magenta"),
                    padding=(1, 2),
                )
            )
            console.print()
        elif other_pending:
            console.print(
                f"  [dim]{len(other_pending)} pending task(s) with no due date today — run [bold]termremind list --pending[/bold] to view.[/dim]\n"
            )

        if md_path is not None and md_items:
            if md_next:
                clean_title, duration = _split_md_title(md_next.title)
                card = Text()
                if md_next.section:
                    card.append(md_next.section, style="bold cyan")
                if duration:
                    if md_next.section:
                        card.append("  ·  ", style="dim")
                    card.append(duration, style="yellow")
                if md_next.section or duration:
                    card.append("\n\n")
                card.append(clean_title, style="bold white")
                card.append(f"  (m{md_next.index})\n", style="dim")
                for d in md_next.details:
                    card.append("\n")
                    card.append_text(_format_detail_rich(d))
                card.append("\n\n")
                card.append("Mark done: ", style="dim")
                card.append(f"termremind done m{md_next.index}", style="bold green")
                card.append("   ·   ", style="dim")
                card.append("TUI: ", style="dim")
                card.append("termremind", style="bold")

                console.print(
                    Panel(
                        card,
                        title=f"[bold green]Next Up · {md_path.name}[/bold green]",
                        title_align="left",
                        subtitle=f"[dim]{md_done}/{len(md_items)} done[/dim]",
                        subtitle_align="right",
                        box=box.ROUNDED,
                        border_style="green",
                        padding=(1, 2),
                    )
                )
            else:
                console.print(
                    Panel(
                        f"[bold green]All {len(md_items)} checklist items in {md_path.name} are done![/bold green]",
                        box=box.ROUNDED,
                        border_style="green",
                        padding=(1, 2),
                    )
                )
            console.print()

        if not has_task_sections and not other_pending and md_next is None and not md_items:
            console.print(
                Panel(
                    "[white]All clear — nothing due today.[/white]\n\n"
                    "[dim]Add a task:[/dim]  [bold]termremind add \"Read chapter 2\" --in 45m[/bold]\n"
                    "[dim]Link a plan:[/dim] [bold]termremind link path/to/checklist.md[/bold]",
                    title="[bold green]Today[/bold green]",
                    title_align="left",
                    box=box.ROUNDED,
                    border_style="green",
                    padding=(1, 2),
                )
            )
            console.print()
        elif not has_task_sections and not other_pending:
            console.print("[dim]  No standalone tasks due today · Add one: [bold]termremind add \"...\" --in 30m[/bold][/dim]\n")
    else:
        print(f"termremind — {now.strftime('%a, %b %d')}")
        if tasks:
            print(f"Tasks: {progress_bar(done_count, len(tasks), unicode_chars=False)}")
        if overdue:
            _render_tasks_plain(overdue, "\nOverdue:")
        if due_today:
            _render_tasks_plain(due_today, "\nDue Today:")
        if high_pri:
            _render_tasks_plain(high_pri, "\nHigh Priority:")
        if md_path is not None and md_next:
            clean_title, duration = _split_md_title(md_next.title)
            dur_str = f" ({duration})" if duration else ""
            print(f"\nNext from {md_path.name} ({md_done}/{len(md_items)} done):")
            if md_next.section:
                print(f"  [{md_next.section}]")
            print(f"  m{md_next.index}: {clean_title}{dur_str}")
            for d in md_next.details:
                print(f"    - {strip_markdown(d)}")
        elif not (overdue or due_today or high_pri):
            print("  All clear — nothing overdue or due today.")
    return 0


def _toggle_ref(ref: str, done: bool) -> int:
    clean = ref.strip().lower()
    if clean.startswith("m") and clean[1:].isdigit():
        md_path = get_linked_markdown_path()
        if md_path is None:
            print("No Markdown file linked. Run: termremind link <file.md>", file=sys.stderr)
            return 1
        item = set_markdown_item_done(md_path, int(clean[1:]), done)
        print(f"Marked m{item.index} {'done' if done else 'pending'}: {strip_markdown(item.title)}")
        return 0

    tid_str = clean.lstrip("#t")
    if not tid_str.isdigit():
        print("Specify a task id (e.g. `1`) or linked Markdown item (e.g. `m1`).", file=sys.stderr)
        return 1

    tasks = load_tasks()
    task = _find_task(tasks, int(tid_str))
    if not task:
        print(f"Task #{tid_str} not found.", file=sys.stderr)
        return 1

    if done and task.repeat and task.due_at:
        task.due_at = next_occurrence(task.due_at, task.repeat)
        task.notified = False
        task.done = False
        task.completed_at = format_dt(now_local())
        save_tasks(tasks)
        print(f"Completed recurring task #{task.id}. Next occurrence: {task.due_at}")
        return 0

    task.done = done
    task.completed_at = format_dt(now_local()) if done else None
    save_tasks(tasks)
    print(f"Marked #{task.id} {'done' if done else 'pending'}: {task.text}")
    return 0


def _cmd_done(args: argparse.Namespace) -> int:
    return _toggle_ref(args.target, True)


def _cmd_undo(args: argparse.Namespace) -> int:
    return _toggle_ref(args.target, False)


def _cmd_edit(args: argparse.Namespace) -> int:
    tid_str = args.target.strip().lstrip("#t")
    if not tid_str.isdigit():
        raise ValueError("Provide a numeric task ID, e.g. `termremind edit 1 --text '...'`.")
    tasks = load_tasks()
    task = _find_task(tasks, int(tid_str))
    if not task:
        print(f"Task #{tid_str} not found.", file=sys.stderr)
        return 1

    if args.text is not None:
        task.text = args.text.strip()
    if args.priority is not None:
        task.priority = args.priority
    if args.note is not None:
        task.note = args.note
    if args.tag is not None:
        task.tags = normalize_tags(args.tag)
    if args.clear_due:
        task.due_at = None
        task.repeat = None
        task.notified = False
    elif any((args.at, args.in_dur, args.time)):
        task.due_at = parse_due_spec(at=args.at, in_dur=args.in_dur, time_only=args.time)
        task.notified = False
    if args.repeat is not None:
        task.repeat = None if args.repeat == "none" else args.repeat
        if task.repeat and not task.due_at:
            raise ValueError("Setting --repeat requires a due time.")

    save_tasks(tasks)
    print(f"Updated #{task.id}: {task.text}")
    return 0


def _cmd_rm(args: argparse.Namespace) -> int:
    tid_str = args.target.strip().lstrip("#t")
    if not tid_str.isdigit():
        print("Provide a numeric task ID, e.g. `termremind rm 1`.", file=sys.stderr)
        return 1
    tid = int(tid_str)
    tasks = load_tasks()
    kept = [t for t in tasks if t.id != tid]
    if len(kept) == len(tasks):
        print(f"Task #{tid} not found.", file=sys.stderr)
        return 1
    save_tasks(kept)
    print(f"Removed #{tid}.")
    return 0


def _cmd_clear_done(_args: argparse.Namespace) -> int:
    tasks = load_tasks()
    kept = [t for t in tasks if not t.done]
    removed = len(tasks) - len(kept)
    save_tasks(kept)
    print(f"Cleared {removed} completed task(s).")
    return 0


def _cmd_search(args: argparse.Namespace) -> int:
    q = args.query.strip().lower()
    tasks = load_tasks()
    matches = [
        t for t in tasks
        if q in t.text.lower() or q in t.note.lower() or any(q in tag for tag in t.tags)
    ]
    _render_tasks_plain(matches, f"Search results for '{args.query}':")
    return 0


def _cmd_export(args: argparse.Namespace) -> int:
    tasks = load_tasks()
    if args.format == "json":
        from dataclasses import asdict
        out = json.dumps([asdict(t) for t in tasks], indent=2)
    else:
        lines = ["# termremind Tasks", ""]
        for t in tasks:
            mark = "x" if t.done else " "
            extras = []
            if t.due_at:
                extras.append(f"due {t.due_at}")
            if t.repeat:
                extras.append(f"repeat {t.repeat}")
            if t.priority != "normal":
                extras.append(f"priority {t.priority}")
            if t.tags:
                extras.append(_format_tags(t.tags))
            suffix = f" ({', '.join(extras)})" if extras else ""
            lines.append(f"- [{mark}] {t.text}{suffix}")
        out = "\n".join(lines) + "\n"

    if args.out:
        Path(args.out).expanduser().write_text(out, encoding="utf-8")
        print(f"Exported {len(tasks)} task(s) to {args.out}")
    else:
        print(out)
    return 0


def _cmd_notify(args: argparse.Namespace) -> int:
    if args.test:
        ok = send_notification("termremind test", "Desktop notifications are working!")
        print("Sent test notification." if ok else "Failed to send notification.")
        return 0 if ok else 1

    now = now_local()
    tasks = load_tasks()
    changed = False
    sent = 0

    for t in tasks:
        if t.done or t.notified or not t.due_at:
            continue
        if t.is_overdue(now):
            ok = send_notification(f"Reminder #{t.id}", t.text, urgency="normal")
            if ok:
                sent += 1
                if t.repeat:
                    t.due_at = next_occurrence(t.due_at, t.repeat, after=now)
                    t.notified = False
                else:
                    t.notified = True
                changed = True

    if changed:
        save_tasks(tasks)

    if args.daily:
        overdue_n = sum(1 for t in tasks if t.is_overdue(now))
        today_n = sum(1 for t in tasks if t.is_due_today(now) and not t.is_overdue(now))
        pending_n = sum(1 for t in tasks if not t.done)
        lines = [f"Pending: {pending_n} | Due today: {today_n} | Overdue: {overdue_n}"]

        md_path = get_linked_markdown_path()
        if md_path is not None:
            items, _ = parse_markdown_checklist(md_path)
            nxt = next((i for i in items if not i.done), None)
            if nxt:
                lines.append(f"Next in {md_path.name}: {strip_markdown(nxt.title)}")

        if pending_n or md_path is not None:
            send_notification("termremind Daily Digest", "\n".join(lines), urgency="normal")
            sent += 1

    if args.verbose and sent == 0:
        print("No reminders due.")
    return 0


def _cmd_link(args: argparse.Namespace) -> int:
    path = Path(args.path).expanduser().resolve()
    if not path.exists():
        raise FileNotFoundError(f"File not found: {path}")
    items, _ = parse_markdown_checklist(path)
    cfg = load_config()
    cfg.linked_markdown = str(path)
    save_config(cfg)
    print(f"Linked {path} ({len(items)} top-level checklist items found).")
    return 0


def _cmd_unlink(_args: argparse.Namespace) -> int:
    cfg = load_config()
    cfg.linked_markdown = None
    save_config(cfg)
    print("Unlinked Markdown checklist.")
    return 0


def _cmd_install_timer(args: argparse.Namespace) -> int:
    msg = install_timer(args.time)
    cfg = load_config()
    cfg.daily_time = args.time
    save_config(cfg)
    print(msg)
    return 0


def _cmd_remove_timer(_args: argparse.Namespace) -> int:
    print(remove_timer())
    return 0


def _cmd_status(_args: argparse.Namespace) -> int:
    cfg = load_config()
    print(f"Linked Markdown: {cfg.linked_markdown or 'none'}")
    print(f"Daily digest:    {cfg.daily_time}")
    print("\nScheduler:")
    print(timer_status())
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="termremind",
        description="Cross-platform terminal todo & desktop reminder app.",
    )
    p.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    sub = p.add_subparsers(dest="command")

    sub.add_parser("tui", help="Launch interactive terminal UI (default)")
    sub.add_parser("today", help="Show overdue, due-today, and high-priority items")

    pl = sub.add_parser("list", help="List tasks and optional linked Markdown checklist")
    pl.add_argument("--pending", action="store_true")
    pl.add_argument("--done", action="store_true")
    pl.add_argument("--overdue", action="store_true")
    pl.add_argument("--tag")
    pl.add_argument("--priority", choices=PRIORITIES)
    pl.add_argument("--no-md", action="store_true", help="Hide linked Markdown checklist")

    pa = sub.add_parser("add", help="Add a task or timed reminder")
    pa.add_argument("text")
    pa.add_argument("--at", help="Due date/time: 'YYYY-MM-DD HH:MM', 'tomorrow 09:00', 'today 18:30'")
    pa.add_argument("--in", dest="in_dur", help="Relative time: '30m', '2h', '1h30m', '3d'")
    pa.add_argument("--time", help="Next occurrence of 24-hour 'HH:MM'")
    pa.add_argument("--repeat", choices=RECURRENCES, help="Recurring schedule")
    pa.add_argument("-p", "--priority", choices=PRIORITIES, default="normal")
    pa.add_argument("-t", "--tag", action="append", help="Tag(s), repeatable or comma-separated")
    pa.add_argument("--note", help="Extra details/notes")

    pd = sub.add_parser("done", help="Mark a task (e.g. 1) or Markdown item (e.g. m1) done")
    pd.add_argument("target")

    pu = sub.add_parser("undo", help="Mark a task or Markdown item pending again")
    pu.add_argument("target")

    pe = sub.add_parser("edit", help="Edit an existing task")
    pe.add_argument("target")
    pe.add_argument("--text")
    pe.add_argument("--at")
    pe.add_argument("--in", dest="in_dur")
    pe.add_argument("--time")
    pe.add_argument("--clear-due", action="store_true")
    pe.add_argument("--repeat", choices=(*RECURRENCES, "none"))
    pe.add_argument("-p", "--priority", choices=PRIORITIES)
    pe.add_argument("-t", "--tag", action="append")
    pe.add_argument("--note")

    pr = sub.add_parser("rm", help="Delete a task by ID")
    pr.add_argument("target")

    sub.add_parser("clear-done", help="Remove all completed tasks")

    ps = sub.add_parser("search", help="Search tasks by text, note, or tag")
    ps.add_argument("query")

    px = sub.add_parser("export", help="Export tasks as JSON or Markdown")
    px.add_argument("--format", choices=("markdown", "json"), default="markdown")
    px.add_argument("--out", help="Optional output file path")

    pn = sub.add_parser("notify", help="Check due reminders and send OS notifications")
    pn.add_argument("--daily", action="store_true", help="Also send daily digest notification")
    pn.add_argument("--test", action="store_true", help="Send a test notification immediately")
    pn.add_argument("--verbose", action="store_true")

    plk = sub.add_parser("link", help="Link any Markdown/Obsidian checklist file")
    plk.add_argument("path")
    sub.add_parser("unlink", help="Unlink the Markdown checklist file")

    pt = sub.add_parser("install-timer", help="Install OS background reminder timers")
    pt.add_argument("--time", default="21:00", help="Daily digest time HH:MM (default: 21:00)")
    sub.add_parser("remove-timer", help="Remove OS background reminder timers")
    sub.add_parser("status", help="Show config and background scheduler status")
    return p


def main(argv: Optional[list[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    dispatch = {
        None: _cmd_tui,
        "tui": _cmd_tui,
        "today": _cmd_today,
        "list": _cmd_list,
        "add": _cmd_add,
        "done": _cmd_done,
        "undo": _cmd_undo,
        "edit": _cmd_edit,
        "rm": _cmd_rm,
        "clear-done": _cmd_clear_done,
        "search": _cmd_search,
        "export": _cmd_export,
        "notify": _cmd_notify,
        "link": _cmd_link,
        "unlink": _cmd_unlink,
        "install-timer": _cmd_install_timer,
        "remove-timer": _cmd_remove_timer,
        "status": _cmd_status,
    }
    try:
        return dispatch[args.command](args)
    except (FileNotFoundError, ValueError, RuntimeError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

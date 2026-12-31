"""Command-line interface for termremind."""

from __future__ import annotations

import argparse
import calendar as pycal
import datetime as dt
import json
import re
import sys
from dataclasses import asdict
from pathlib import Path
from typing import Optional

from . import __version__
from .models import (
    PRIORITIES,
    RECURRENCES,
    MarkdownItem,
    Task,
    format_dt,
    format_repeat_label,
    next_occurrence,
    normalize_tags,
    now_local,
    parse_date_only,
    parse_due_spec,
    parse_weekdays,
    progress_bar,
    split_md_title,
    strip_markdown,
    task_occurs_on,
)
from .notifier import send_notification
from .scheduler import install_timer, remove_timer, timer_status
from .storage import (
    get_linked_markdown_path,
    load_config,
    load_linked_markdown_items,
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


_TASK_ID_RE = re.compile(r"^#?t?(\d+)$")


def _parse_task_id(raw: str) -> Optional[int]:
    m = _TASK_ID_RE.fullmatch(raw.strip().lower())
    return int(m.group(1)) if m else None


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


def _render_tasks_plain(tasks: list[Task], header: str) -> None:
    print(header)
    if not tasks:
        print("  (no tasks)")
        return
    for t in tasks:
        mark = "x" if t.done else " "
        due = f" @ {t.due_at}" if t.due_at else ""
        rep_label = format_repeat_label(t.repeat, t.repeat_days)
        rep = f" [{rep_label}]" if rep_label else ""
        tags = f" {_format_tags(t.tags)}" if t.tags else ""
        pri = " [!]" if t.priority == "high" else (" [~]" if t.priority == "low" else "")
        overdue = " (OVERDUE)" if t.is_overdue() else ""
        print(f"  [{mark}] #{t.id}{pri} {t.text}{due}{rep}{overdue}{tags}")


def _cmd_tui(_args: argparse.Namespace) -> int:
    return launch_tui()


def _cmd_add(args: argparse.Namespace) -> int:
    repeat_days = parse_weekdays(args.days)
    repeat = args.repeat
    if repeat_days and not repeat:
        repeat = "custom"
    elif repeat_days and repeat and repeat != "custom":
        raise ValueError("Use --days for custom weekday repeats (without combining with --repeat).")

    due_at = parse_due_spec(at=args.at, in_dur=args.in_dur, time_only=args.time)
    if repeat and not due_at:
        if repeat == "custom" and repeat_days:
            # Default to next matching weekday at 09:00
            today = now_local()
            for offset in range(0, 8):
                cand = (today + dt.timedelta(days=offset)).replace(hour=9, minute=0, second=0, microsecond=0)
                if cand.weekday() in repeat_days and cand > today:
                    due_at = format_dt(cand)
                    break
        else:
            raise ValueError("--repeat requires a due time (--time, --in, or --at).")

    tasks = load_tasks()
    task = Task(
        id=_next_id(tasks),
        text=args.text.strip(),
        priority=args.priority,
        tags=normalize_tags(args.tag),
        note=args.note or "",
        due_at=due_at,
        repeat=repeat,
        repeat_days=repeat_days,
    )
    tasks.append(task)
    save_tasks(tasks)

    rep_label = format_repeat_label(task.repeat, task.repeat_days)
    parts = [f"Added #{task.id}: {task.text}"]
    if due_at:
        parts.append(f"(reminder {due_at}" + (f", repeats {rep_label}" if rep_label else "") + ")")
    print(" ".join(parts))
    return 0


def _cmd_list(args: argparse.Namespace) -> int:
    all_tasks = load_tasks()
    _md_path, all_md_items = load_linked_markdown_items()
    if args.no_md:
        all_md_items = []

    tasks = list(all_tasks)
    md_items = list(all_md_items)
    if args.pending:
        tasks = [t for t in tasks if not t.done]
        md_items = [i for i in md_items if not i.done]
    elif args.done:
        tasks = [t for t in tasks if t.done]
        md_items = [i for i in md_items if i.done]
    if args.overdue:
        tasks = [t for t in tasks if t.is_overdue()]
        md_items = []
    if args.tag:
        want = args.tag.strip().lstrip("#").lower()
        tasks = [t for t in tasks if want in t.tags]
        md_items = []
    if args.priority:
        tasks = [t for t in tasks if t.priority == args.priority]
        md_items = []

    all_done = sum(1 for t in all_tasks if t.done) + sum(1 for i in all_md_items if i.done)
    all_total = len(all_tasks) + len(all_md_items)
    bar = progress_bar(all_done, all_total, width=14)

    if HAS_RICH:
        console = Console()
        tbl = Table(title=f"Tasks  {bar}", box=box.ROUNDED, header_style="bold cyan")
        tbl.add_column("ID", width=5, justify="right")
        tbl.add_column("St", width=3, justify="center")
        tbl.add_column("Pri", width=6)
        tbl.add_column("Task")
        tbl.add_column("Tags", width=16)
        tbl.add_column("Due / Repeat", width=24)

        for t in tasks:
            mark = "[green]✓[/green]" if t.done else "[dim]·[/dim]"
            pri_col = {"high": "[red]high[/red]", "normal": "normal", "low": "[dim]low[/dim]"}[t.priority]
            text = f"[dim strike]{t.text}[/dim strike]" if t.done else t.text
            due = t.due_at or "—"
            rep_label = format_repeat_label(t.repeat, t.repeat_days)
            if rep_label:
                due += f" ({rep_label})"
            if t.is_overdue():
                due = f"[bold red]{due} DUE[/bold red]"
            tbl.add_row(f"#{t.id}", mark, pri_col, text, _format_tags(t.tags) or "—", due)

        for i in md_items:
            clean_title, duration = split_md_title(i.title)
            mark = "[green]✓[/green]" if i.done else "[dim]·[/dim]"
            text = f"[dim strike]{clean_title}[/dim strike]" if i.done else clean_title
            tbl.add_row("·", mark, "normal", text, "—", duration or "—")

        console.print(tbl)
    else:
        _render_tasks_plain(tasks, f"Tasks {bar}")
        for i in md_items:
            clean_title, duration = split_md_title(i.title)
            mark = "x" if i.done else " "
            dur = f" ({duration})" if duration else ""
            print(f"  [{mark}] {clean_title}{dur}")
    return 0


def _cmd_completed(args: argparse.Namespace) -> int:
    tasks = load_tasks()
    _md_path, md_items = load_linked_markdown_items()

    done_tasks = [t for t in tasks if t.done]
    pending_tasks = [t for t in tasks if not t.done]
    done_md = [i for i in md_items if i.done]
    pending_md = [i for i in md_items if not i.done]

    total_done = len(done_tasks) + len(done_md)
    total_pending = len(pending_tasks) + len(pending_md)
    total = total_done + total_pending
    bar = progress_bar(total_done, total, width=16)

    if HAS_RICH:
        console = Console()
        header = Text()
        header.append("Completed & Remaining", style="bold green")
        header.append("  ·  ", style="dim")
        header.append(bar, style="cyan")
        console.print()
        console.print(header)
        console.print()

        done_body = Table.grid(expand=True, padding=(0, 1))
        done_body.add_column("Mark", width=3, no_wrap=True)
        done_body.add_column("Task", ratio=1)
        done_body.add_column("When", justify="right", style="dim", no_wrap=True)
        if done_tasks or done_md:
            for t in done_tasks:
                done_body.add_row("[green]✓[/green]", f"[dim strike]{t.text}[/dim strike]", t.completed_at or "")
            for i in done_md:
                clean_title, _ = split_md_title(i.title)
                done_body.add_row("[green]✓[/green]", f"[dim strike]{clean_title}[/dim strike]", "")
        else:
            done_body.add_row("", "[dim]Nothing completed yet.[/dim]", "")

        console.print(
            Panel(
                done_body,
                title=f"[bold green]Completed ({total_done})[/bold green]",
                title_align="left",
                box=box.ROUNDED,
                border_style="green",
                padding=(1, 2),
            )
        )
        console.print()

        rem_body = Table.grid(expand=True, padding=(0, 1))
        rem_body.add_column("Mark", width=3, no_wrap=True)
        rem_body.add_column("Task", ratio=1)
        rem_body.add_column("Meta", justify="right", style="dim", no_wrap=True)
        if pending_tasks or pending_md:
            for t in pending_tasks:
                meta = t.due_at or ""
                if t.is_overdue():
                    meta = f"[red]{meta} DUE[/red]"
                rem_body.add_row("[dim]○[/dim]", t.text, meta)
            shown_md = pending_md if args.all else pending_md[:15]
            for i in shown_md:
                clean_title, duration = split_md_title(i.title)
                rem_body.add_row("[dim]○[/dim]", clean_title, duration)
            if not args.all and len(pending_md) > 15:
                rem_body.add_row("", f"[dim]... and {len(pending_md) - 15} more (run: termremind completed --all)[/dim]", "")
        else:
            rem_body.add_row("", "[bold green]Everything is done![/bold green]", "")

        console.print(
            Panel(
                rem_body,
                title=f"[bold yellow]Still To Do ({total_pending})[/bold yellow]",
                title_align="left",
                box=box.ROUNDED,
                border_style="yellow" if total_pending else "green",
                padding=(1, 2),
            )
        )
        console.print()
    else:
        print(f"Completed & Remaining  {bar}\n")
        print(f"Completed ({total_done}):")
        for t in done_tasks:
            print(f"  [x] {t.text} ({t.completed_at or 'done'})")
        for i in done_md:
            print(f"  [x] {split_md_title(i.title)[0]}")
        print(f"\nStill To Do ({total_pending}):")
        for t in pending_tasks:
            print(f"  [ ] {t.text}" + (f" @ {t.due_at}" if t.due_at else ""))
        shown_md = pending_md if args.all else pending_md[:15]
        for i in shown_md:
            print(f"  [ ] {split_md_title(i.title)[0]}")
        if not args.all and len(pending_md) > 15:
            print(f"  ... and {len(pending_md) - 15} more (run: termremind completed --all)")
    return 0


def _cmd_calendar(args: argparse.Namespace) -> int:
    today = now_local().date()
    if args.day:
        focus_day = parse_date_only(args.day)
        year, month = focus_day.year, focus_day.month
    elif args.month:
        try:
            dt_m = dt.datetime.strptime(args.month.strip(), "%Y-%m")
            year, month = dt_m.year, dt_m.month
        except ValueError as exc:
            raise ValueError("Use --month 'YYYY-MM', e.g. '2027-01'.") from exc
        focus_day = None
    else:
        year, month = today.year, today.month
        if args.next:
            month += 1
            if month > 12:
                month = 1
                year += 1
        focus_day = None

    tasks = load_tasks()
    cal = pycal.Calendar(firstweekday=0)
    weeks = cal.monthdatescalendar(year, month)
    month_label = dt.date(year, month, 1).strftime("%B %Y")

    # Map dates in this month to scheduled tasks (including recurrences!)
    day_tasks: dict[dt.date, list[Task]] = {}
    for week in weeks:
        for d in week:
            if d.month != month:
                continue
            hits = [t for t in tasks if task_occurs_on(t, d)]
            if hits:
                day_tasks[d] = hits

    if HAS_RICH:
        console = Console()
        grid = Table(title=f"[bold cyan]{month_label}[/bold cyan]", box=box.ROUNDED, show_lines=True, header_style="bold white")
        for dow in ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"):
            grid.add_column(dow, width=8, justify="center")

        for week in weeks:
            row_cells: list[Text] = []
            for d in week:
                cell = Text()
                if d.month != month:
                    cell.append(f"{d.day:>2}", style="dim")
                else:
                    hits = day_tasks.get(d, [])
                    is_today = d == today
                    is_focus = focus_day == d
                    has_overdue = any(t.is_overdue() for t in hits) and d <= today
                    num_style = "bold reverse green" if is_today else ("bold reverse cyan" if is_focus else "bold white")
                    cell.append(f" {d.day:>2} ", style=num_style)
                    if hits:
                        badge_style = "bold red" if has_overdue else "bold yellow"
                        cell.append(f"\n• {len(hits)}", style=badge_style)
                    else:
                        cell.append("\n ")
                row_cells.append(cell)
            grid.add_row(*row_cells)

        console.print()
        console.print(grid)
        console.print()

        if focus_day is not None:
            hits = [t for t in tasks if task_occurs_on(t, focus_day)]
            body = Table.grid(expand=True, padding=(0, 1))
            body.add_column("Time", width=6, style="cyan", no_wrap=True)
            body.add_column("Task", ratio=1)
            body.add_column("Repeat", justify="right", style="dim", no_wrap=True)
            if hits:
                for t in hits:
                    t_str = t.due_at.split(" ")[1] if t.due_at and " " in t.due_at else "—"
                    rep = format_repeat_label(t.repeat, t.repeat_days)
                    body.add_row(t_str, t.text, rep)
            else:
                body.add_row("", "[dim]No tasks scheduled on this day.[/dim]", "")
            console.print(
                Panel(
                    body,
                    title=f"[bold]{focus_day.strftime('%a, %b %d, %Y')}[/bold]",
                    title_align="left",
                    box=box.ROUNDED,
                    border_style="cyan",
                    padding=(1, 2),
                )
            )
            console.print()
        else:
            if day_tasks:
                agenda = Table(title="Scheduled This Month", box=box.SIMPLE_HEAD, header_style="bold yellow")
                agenda.add_column("Date", width=12)
                agenda.add_column("Time", width=6)
                agenda.add_column("Task")
                agenda.add_column("Repeat", width=18)
                for d in sorted(day_tasks):
                    for t in day_tasks[d]:
                        t_str = t.due_at.split(" ")[1] if t.due_at and " " in t.due_at else "—"
                        rep = format_repeat_label(t.repeat, t.repeat_days)
                        d_style = "bold green" if d == today else ("red" if d < today else "white")
                        agenda.add_row(f"[{d_style}]{d.strftime('%b %d (%a)')}[/{d_style}]", t_str, t.text, rep or "once")
                console.print(agenda)
            else:
                console.print("[dim]No scheduled tasks this month. Add one with: termremind add \"...\" --at \"2027-01-15 09:00\" --repeat monthly[/dim]\n")
    else:
        print(f"=== {month_label} ===")
        print(pycal.TextCalendar(firstweekday=0).formatmonth(year, month))
        target_dates = [focus_day] if focus_day else sorted(day_tasks)
        for d in target_dates:
            hits = day_tasks.get(d, []) if focus_day is None else [t for t in tasks if task_occurs_on(t, d)]
            for t in hits:
                rep = format_repeat_label(t.repeat, t.repeat_days)
                print(f"  {d.isoformat()}: {t.text}" + (f" ({rep})" if rep else ""))
    return 0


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

    md_path, md_items = load_linked_markdown_items()
    md_done = sum(1 for i in md_items if i.done)
    md_next = next((i for i in md_items if not i.done), None)

    total_done = sum(1 for t in tasks if t.done) + md_done
    total_all = len(tasks) + len(md_items)
    has_task_sections = bool(overdue or due_today or high_pri)

    if HAS_RICH:
        console = Console()
        date_str = now.strftime("%a, %b %d")
        header = Text()
        header.append("termremind", style="bold green")
        header.append("  ·  ", style="dim")
        header.append(date_str, style="bold white")
        if total_all:
            header.append("  ·  ", style="dim")
            header.append(progress_bar(total_done, total_all, width=10), style="green")
            header.append(f"  ({total_all - total_done} left)", style="dim")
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
                    rep_label = format_repeat_label(t.repeat, t.repeat_days)
                    if rep_label:
                        meta_parts.append(rep_label)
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

        if md_next is not None:
            clean_title, duration = split_md_title(md_next.title)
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
            for d in md_next.details:
                card.append("\n")
                card.append_text(_format_detail_rich(d))
            card.append("\n\n")
            card.append("Calendar: ", style="dim")
            card.append("termremind cal", style="bold")
            card.append("   ·   ", style="dim")
            card.append("Completed: ", style="dim")
            card.append("termremind completed", style="bold")
            card.append("   ·   ", style="dim")
            card.append("TUI: ", style="dim")
            card.append("termremind", style="bold")

            console.print(
                Panel(
                    card,
                    title="[bold green]Next Up[/bold green]",
                    title_align="left",
                    subtitle=f"[dim]{total_done}/{total_all} done[/dim]",
                    subtitle_align="right",
                    box=box.ROUNDED,
                    border_style="green",
                    padding=(1, 2),
                )
            )
            console.print()
        elif md_items and not has_task_sections and not other_pending:
            console.print(
                Panel(
                    f"[bold green]All {total_done} items completed![/bold green]",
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
                    "[dim]Calendar:[/dim]    [bold]termremind cal[/bold]\n"
                    "[dim]Link a plan:[/dim] [bold]termremind link path/to/checklist.md[/bold]",
                    title="[bold green]Today[/bold green]",
                    title_align="left",
                    box=box.ROUNDED,
                    border_style="green",
                    padding=(1, 2),
                )
            )
            console.print()
    else:
        print(f"termremind — {now.strftime('%a, %b %d')}  ({total_done}/{total_all} done)")
        if overdue:
            _render_tasks_plain(overdue, "\nOverdue:")
        if due_today:
            _render_tasks_plain(due_today, "\nDue Today:")
        if high_pri:
            _render_tasks_plain(high_pri, "\nHigh Priority:")
        if md_next is not None:
            clean_title, duration = split_md_title(md_next.title)
            dur_str = f" ({duration})" if duration else ""
            print("\nNext Up:")
            if md_next.section:
                print(f"  [{md_next.section}]")
            print(f"  {clean_title}{dur_str}")
            for d in md_next.details:
                print(f"    - {strip_markdown(d)}")
        elif not (overdue or due_today or high_pri):
            print("  All clear — nothing overdue or due today.")
    return 0


def _toggle_ref(ref: str, done: bool) -> int:
    clean = ref.strip().lower()
    if done and clean == "next":
        md_path, md_items = load_linked_markdown_items()
        if md_path is None:
            print("No Markdown file linked. Run: termremind link <file.md>", file=sys.stderr)
            return 1
        nxt = next((i for i in md_items if not i.done), None)
        if nxt is None:
            print("No pending checklist items left!")
            return 0
        item = set_markdown_item_done(md_path, nxt.index, True)
        print(f"Marked done: {split_md_title(item.title)[0]}")
        return 0

    if clean.startswith("m") and clean[1:].isdigit():
        md_path = get_linked_markdown_path()
        if md_path is None:
            print("No Markdown file linked. Run: termremind link <file.md>", file=sys.stderr)
            return 1
        item = set_markdown_item_done(md_path, int(clean[1:]), done)
        print(f"Marked {'done' if done else 'pending'}: {split_md_title(item.title)[0]}")
        return 0

    tid = _parse_task_id(clean)
    if tid is None:
        print("Specify a task id (e.g. `1`), `next`, or checklist item (e.g. `m1`).", file=sys.stderr)
        return 1

    tasks = load_tasks()
    task = _find_task(tasks, tid)
    if not task:
        print(f"Task #{tid} not found.", file=sys.stderr)
        return 1

    if done and task.repeat and task.due_at:
        task.due_at = next_occurrence(task.due_at, task.repeat, weekdays=task.repeat_days)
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
    tid = _parse_task_id(args.target)
    if tid is None:
        raise ValueError("Provide a numeric task ID, e.g. `termremind edit 1 --text '...'`.")
    if args.days and args.repeat and args.repeat not in ("custom", "none"):
        raise ValueError("Use --days for custom weekday repeats (without combining with --repeat).")
    if args.clear_due and (args.repeat not in (None, "none") or args.days):
        raise ValueError("Cannot combine --clear-due with --repeat or --days.")

    tasks = load_tasks()
    task = _find_task(tasks, tid)
    if not task:
        print(f"Task #{tid} not found.", file=sys.stderr)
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
        task.repeat_days = None
        task.notified = False
    elif any((args.at, args.in_dur, args.time)):
        task.due_at = parse_due_spec(at=args.at, in_dur=args.in_dur, time_only=args.time)
        task.notified = False
    if args.days is not None:
        task.repeat_days = parse_weekdays(args.days)
        task.repeat = "custom" if task.repeat_days else None
        if task.repeat and not task.due_at:
            raise ValueError("Setting --days requires a due time (or add one with --time/--at).")
    elif args.repeat is not None:
        task.repeat = None if args.repeat == "none" else args.repeat
        if task.repeat != "custom":
            task.repeat_days = None
        if task.repeat and not task.due_at:
            raise ValueError("Setting --repeat requires a due time.")

    save_tasks(tasks)
    print(f"Updated #{task.id}: {task.text}")
    return 0


def _cmd_rm(args: argparse.Namespace) -> int:
    tid = _parse_task_id(args.target)
    if tid is None:
        print("Provide a numeric task ID, e.g. `termremind rm 1`.", file=sys.stderr)
        return 1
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
        out = json.dumps([asdict(t) for t in tasks], indent=2)
    else:
        lines = ["# termremind Tasks", ""]
        for t in tasks:
            mark = "x" if t.done else " "
            extras = []
            if t.due_at:
                extras.append(f"due {t.due_at}")
            rep_label = format_repeat_label(t.repeat, t.repeat_days)
            if rep_label:
                extras.append(f"repeat {rep_label}")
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
                    t.due_at = next_occurrence(t.due_at, t.repeat, after=now, weekdays=t.repeat_days)
                    t.notified = False
                else:
                    t.notified = True
                changed = True

    if changed:
        save_tasks(tasks)

    if args.daily:
        overdue_n = sum(1 for t in tasks if t.is_overdue(now))
        today_n = sum(1 for t in tasks if t.is_due_today(now) and not t.is_overdue(now))
        _md_path, md_items = load_linked_markdown_items()
        pending_n = sum(1 for t in tasks if not t.done) + sum(1 for i in md_items if not i.done)
        lines = [f"Pending: {pending_n} | Due today: {today_n} | Overdue: {overdue_n}"]

        md_next = next((i for i in md_items if not i.done), None)
        if md_next is not None:
            lines.append(f"Next up: {split_md_title(md_next.title)[0]}")

        if pending_n or md_next is not None:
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
    print(f"Linked {path} ({len(items)} checklist items synced).")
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
    print(f"Linked file:     {cfg.linked_markdown or 'none'}")
    print(f"Daily digest:    {cfg.daily_time}")
    print("\nScheduler:")
    print(timer_status())
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="termremind",
        description="Cross-platform terminal todo, calendar & desktop reminder app.",
    )
    p.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    sub = p.add_subparsers(dest="command")

    sub.add_parser("tui", help="Launch interactive terminal UI (default)")
    sub.add_parser("today", help="Show overdue, due-today, high-priority, and next-up items")
    pcomp = sub.add_parser("completed", help="Show completed items and what remains to be done")
    pcomp.add_argument("--all", action="store_true", help="Show all remaining checklist items without truncating")

    pc = sub.add_parser("calendar", aliases=["cal"], help="Show month calendar with scheduled & recurring tasks")
    pc.add_argument("--month", help="Month to display ('YYYY-MM')")
    pc.add_argument("--day", help="Show agenda for a specific day ('YYYY-MM-DD', 'today', 'tomorrow')")
    pc.add_argument("--next", action="store_true", help="Show next month")

    pl = sub.add_parser("list", help="List tasks and synced checklist items")
    pl.add_argument("--pending", action="store_true")
    pl.add_argument("--done", action="store_true")
    pl.add_argument("--overdue", action="store_true")
    pl.add_argument("--tag")
    pl.add_argument("--priority", choices=PRIORITIES)
    pl.add_argument("--no-md", action="store_true", help="Hide synced checklist items")

    pa = sub.add_parser("add", help="Add a task or timed/recurring reminder")
    pa.add_argument("text")
    pa.add_argument("--at", help="Due date/time: 'YYYY-MM-DD HH:MM', 'tomorrow 09:00', 'today 18:30'")
    pa.add_argument("--in", dest="in_dur", help="Relative time: '30m', '2h', '1h30m', '3d'")
    pa.add_argument("--time", help="Next occurrence of 24-hour 'HH:MM'")
    pa.add_argument("--repeat", choices=RECURRENCES, help="Recurring schedule")
    pa.add_argument("--days", help="Specific weekdays to repeat on, e.g. 'mon,wed,fri'")
    pa.add_argument("-p", "--priority", choices=PRIORITIES, default="normal")
    pa.add_argument("-t", "--tag", action="append", help="Tag(s), repeatable or comma-separated")
    pa.add_argument("--note", help="Extra details/notes")

    pd = sub.add_parser("done", help="Mark a task complete (recurring tasks advance automatically)")
    pd.add_argument("target")

    pu = sub.add_parser("undo", help="Mark a task pending again")
    pu.add_argument("target")

    pe = sub.add_parser("edit", help="Edit an existing task")
    pe.add_argument("target")
    pe.add_argument("--text")
    pe.add_argument("--at")
    pe.add_argument("--in", dest="in_dur")
    pe.add_argument("--time")
    pe.add_argument("--clear-due", action="store_true")
    pe.add_argument("--repeat", choices=(*RECURRENCES, "none"))
    pe.add_argument("--days", help="Custom repeat weekdays, e.g. 'mon,wed,fri'")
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

    plk = sub.add_parser("link", help="Sync any Markdown/Obsidian checklist file")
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
        "completed": _cmd_completed,
        "calendar": _cmd_calendar,
        "cal": _cmd_calendar,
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

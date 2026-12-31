"""Interactive cross-platform curses TUI for termremind."""

from __future__ import annotations

import calendar as pycal
import datetime as dt
import re
import textwrap
from typing import Optional

from .models import (
    MarkdownItem,
    PRIORITIES,
    RECURRENCES,
    Task,
    format_dt,
    format_repeat_label,
    next_occurrence,
    normalize_tags,
    now_local,
    parse_due_spec,
    parse_weekdays,
    progress_bar,
    split_md_title,
    strip_markdown,
    task_occurs_on,
)
from .notifier import send_notification
from .storage import (
    load_linked_markdown_items,
    load_tasks,
    save_tasks,
    set_markdown_item_done,
)

try:
    import curses
    HAS_CURSES = True
except ImportError:
    curses = None  # type: ignore[assignment]
    HAS_CURSES = False

_REL_RE = re.compile(r"^\+?(?:(\d+)d)?(?:(\d+)h)?(?:(\d+)m)?$")


def _prompt_line(stdscr: "curses.window", prompt: str) -> Optional[str]:
    h, w = stdscr.getmaxyx()
    curses.echo()
    curses.curs_set(1)
    try:
        stdscr.attron(curses.A_REVERSE)
        stdscr.addstr(h - 1, 0, " " * max(1, w - 1))
        stdscr.addnstr(h - 1, 1, prompt, max(1, w - 3))
        stdscr.attroff(curses.A_REVERSE)
        stdscr.refresh()
        raw = stdscr.getstr(
            h - 1,
            min(len(prompt) + 2, max(1, w - 2)),
            max(1, w - len(prompt) - 3),
        )
        text = raw.decode("utf-8", errors="replace").strip()
    except curses.error:
        text = ""
    finally:
        curses.noecho()
        curses.curs_set(0)
    return text or None


def _parse_inline_due(raw: str, default_date: Optional[dt.date] = None) -> Optional[str]:
    s = raw.strip()
    if not s:
        return None
    if re.match(r"^\d{2}:\d{2}$", s):
        if default_date is not None:
            t_val = dt.datetime.strptime(s, "%H:%M").time()
            return format_dt(dt.datetime.combine(default_date, t_val))
        return parse_due_spec(time_only=s)
    if s.startswith("+") or _REL_RE.match(s.lower()):
        return parse_due_spec(in_dur=s)
    return parse_due_spec(at=s)


def _safe_addnstr(stdscr: "curses.window", y: int, x: int, text: str, n: int, attr: int = 0) -> None:
    h, w = stdscr.getmaxyx()
    if y < 0 or y >= h or x < 0 or x >= w or n <= 0:
        return
    max_n = min(n, w - x - (1 if y == h - 1 else 0))
    if max_n <= 0:
        return
    try:
        stdscr.addnstr(y, x, text, max_n, attr)
    except curses.error:
        pass


def _safe_hline(stdscr: "curses.window", y: int, x: int, n: int) -> None:
    h, w = stdscr.getmaxyx()
    if 0 <= y < h and 0 <= x < w and n > 0:
        try:
            stdscr.hline(y, x, curses.ACS_HLINE, min(n, w - x))
        except curses.error:
            pass


def _safe_vline(stdscr: "curses.window", x: int, y_start: int, y_end: int) -> None:
    h, w = stdscr.getmaxyx()
    if not (0 <= x < w):
        return
    for ry in range(max(0, y_start), min(h, y_end)):
        try:
            stdscr.addch(ry, x, curses.ACS_VLINE)
        except curses.error:
            pass


def _add_task_dialog(stdscr: "curses.window", tasks: list[Task], default_date: Optional[dt.date] = None) -> str:
    text = _prompt_line(stdscr, "New task:")
    if not text:
        return "Cancelled."
    hint = f"Due ({default_date.isoformat()} 09:00, 21:00, +30m, or blank):" if default_date else "Due (+30m, 21:00, tomorrow 09:00, or blank):"
    when_raw = _prompt_line(stdscr, hint)
    due_at = None
    if when_raw:
        try:
            due_at = _parse_inline_due(when_raw, default_date=default_date)
        except ValueError as exc:
            return f"Invalid due time: {exc}"
    elif default_date is not None:
        due_at = format_dt(dt.datetime.combine(default_date, dt.time(9, 0)))

    repeat = None
    repeat_days = None
    if due_at:
        rep_raw = _prompt_line(stdscr, "Repeat (daily/weekdays/weekly/biweekly/monthly/yearly/mon,wed/blank):")
        if rep_raw:
            low = rep_raw.lower().strip()
            if low in RECURRENCES:
                repeat = low
            else:
                try:
                    repeat_days = parse_weekdays(low)
                    repeat = "custom"
                except ValueError as exc:
                    return str(exc)

    pri_raw = _prompt_line(stdscr, "Priority (low/normal/high, default normal):")
    priority = (pri_raw or "normal").lower()
    if priority not in PRIORITIES:
        priority = "normal"

    tags_raw = _prompt_line(stdscr, "Tags (comma-separated, or blank):")
    tags = normalize_tags([tags_raw]) if tags_raw else []
    next_id = max((t.id for t in tasks), default=0) + 1
    tasks.append(
        Task(
            id=next_id,
            text=text,
            due_at=due_at,
            repeat=repeat,
            repeat_days=repeat_days,
            priority=priority,
            tags=tags,
        )
    )
    save_tasks(tasks)
    return f"Added: {text}" + (f" ({due_at})" if due_at else "")


def _draw_calendar_view(
    stdscr: "curses.window",
    tasks: list[Task],
    cal_date: dt.date,
    h: int,
    w: int,
) -> None:
    today = now_local().date()
    cal = pycal.Calendar(firstweekday=0)
    weeks = cal.monthdatescalendar(cal_date.year, cal_date.month)
    split_x = max(36, int(w * 0.52)) if w >= 76 else w - 1

    month_hdr = cal_date.strftime("%B %Y")
    _safe_addnstr(stdscr, 3, 2, f"<  {month_hdr}  >", split_x - 3, curses.color_pair(2) | curses.A_BOLD)
    _safe_addnstr(stdscr, 4, 2, "Mon  Tue  Wed  Thu  Fri  Sat  Sun", split_x - 3, curses.A_DIM)

    y = 6
    for week in weeks:
        if y >= h - 2:
            break
        x = 2
        for d in week:
            hits = [t for t in tasks if d.month == cal_date.month and task_occurs_on(t, d)]
            label = f"{d.day:>2}" + ("*" if hits else " ")
            if d.month != cal_date.month:
                attr = curses.A_DIM
            elif d == cal_date:
                attr = curses.A_REVERSE | curses.A_BOLD
            elif d == today:
                attr = curses.color_pair(1) | curses.A_BOLD
            elif any(t.is_overdue() for t in hits) and d <= today:
                attr = curses.color_pair(5) | curses.A_BOLD
            elif hits:
                attr = curses.color_pair(3) | curses.A_BOLD
            else:
                attr = curses.A_NORMAL
            if x + 3 < split_x:
                _safe_addnstr(stdscr, y, x, label, 3, attr)
            x += 5
        y += 2

    if y + 1 < h - 2:
        _safe_addnstr(stdscr, y + 1, 2, "h/l day · j/k week · [/] month · t today · a add", split_x - 3, curses.A_DIM)

    # Right agenda pane for selected day
    if w >= 76:
        _safe_vline(stdscr, split_x, 3, h - 2)
        dx = split_x + 2
        dw = max(10, w - dx - 1)
        _safe_addnstr(stdscr, 3, dx, cal_date.strftime("%a, %b %d, %Y"), dw, curses.color_pair(2) | curses.A_BOLD)
        hits = [t for t in tasks if task_occurs_on(t, cal_date)]
        ay = 5
        if not hits:
            _safe_addnstr(stdscr, ay, dx, "No tasks scheduled. Press 'a' to add one here.", dw, curses.A_DIM)
        else:
            for t in hits:
                if ay >= h - 2:
                    break
                t_str = t.due_at.split(" ")[1] if t.due_at and " " in t.due_at else "--:--"
                rep = format_repeat_label(t.repeat, t.repeat_days)
                suffix = f" ({rep})" if rep else ""
                for wrapped in textwrap.wrap(f"{t_str}  {t.text}{suffix}", width=dw):
                    if ay >= h - 2:
                        break
                    attr = curses.color_pair(5) if t.is_overdue() else curses.A_NORMAL
                    _safe_addnstr(stdscr, ay, dx, wrapped, dw, attr)
                    ay += 1
                ay += 1


def _run_curses_ui(stdscr: "curses.window") -> None:
    curses.curs_set(0)
    curses.use_default_colors()
    if curses.has_colors():
        curses.init_pair(1, curses.COLOR_GREEN, -1)   # done / today
        curses.init_pair(2, curses.COLOR_CYAN, -1)    # headers
        curses.init_pair(3, curses.COLOR_YELLOW, -1)  # metadata / scheduled
        curses.init_pair(4, curses.COLOR_MAGENTA, -1) # high priority
        curses.init_pair(5, curses.COLOR_RED, -1)     # overdue

    tabs = ["Pending", "Completed", "Calendar", "All"]
    tab_idx = 0
    selected = 0
    scroll = 0
    cal_date = now_local().date()
    status_msg = "j/k move · Space toggle · a add · d delete · Tab view · n notify · q quit"

    while True:
        try:
            tasks = load_tasks()
        except RuntimeError as exc:
            status_msg = str(exc)
            tasks = []
        md_path, md_items = load_linked_markdown_items()

        pending_tasks = [t for t in tasks if not t.done]
        pending_tasks.sort(key=lambda t: (0 if t.is_overdue() else 1, t.due_at or "9999", t.id))
        done_tasks = [t for t in tasks if t.done]
        pending_md = [mi for mi in md_items if not mi.done]
        done_md = [mi for mi in md_items if mi.done]

        items: list[tuple[str, object]] = []
        if tab_idx == 0:  # Pending
            items = [("task", t) for t in pending_tasks] + [("md", mi) for mi in pending_md]
        elif tab_idx == 1:  # Completed
            items = [("task", t) for t in done_tasks] + [("md", mi) for mi in done_md]
        elif tab_idx == 3:  # All
            items = [("task", t) for t in tasks] + [("md", mi) for mi in md_items]

        selected = max(0, min(selected, len(items) - 1)) if items else 0
        h, w = stdscr.getmaxyx()
        stdscr.erase()

        total_done = len(done_tasks) + len(done_md)
        total_all = len(tasks) + len(md_items)
        remaining = total_all - total_done
        bar = progress_bar(total_done, total_all, width=12)
        header = f" termremind  |  {bar}  |  Done: {total_done}  Left: {remaining}"
        _safe_addnstr(stdscr, 0, 0, header, max(1, w - 1), curses.color_pair(2) | curses.A_BOLD)

        tx = 1
        for i, name in enumerate(tabs):
            label = f" [{name}] " if i == tab_idx else f"  {name}  "
            attr = (curses.A_REVERSE | curses.A_BOLD) if i == tab_idx else curses.A_DIM
            if tx < w - 1:
                _safe_addnstr(stdscr, 1, tx, label, w - tx - 1, attr)
            tx += len(label) + 1

        _safe_hline(stdscr, 2, 0, max(1, w - 1))

        if tab_idx == 2:
            _draw_calendar_view(stdscr, tasks, cal_date, h, w)
        else:
            list_h = max(3, h - 5)
            split_x = max(36, int(w * 0.56)) if w >= 78 else w - 1

            if selected < scroll:
                scroll = selected
            elif selected >= scroll + list_h:
                scroll = selected - list_h + 1

            if not items:
                msg = (
                    "Nothing completed yet — check off a task to see it here."
                    if tab_idx == 1
                    else "All clear! Press 'a' to add a task or reminder."
                )
                _safe_addnstr(stdscr, 4, 2, msg, max(1, w - 3), curses.A_DIM)
            else:
                for row in range(list_h):
                    idx = scroll + row
                    if idx >= len(items):
                        break
                    kind, obj = items[idx]
                    y = 3 + row
                    is_sel = idx == selected
                    if kind == "task":
                        assert isinstance(obj, Task)
                        mark = "[x]" if obj.done else "[ ]"
                        pri = "!" if obj.priority == "high" else " "
                        due = f" @{obj.due_at}" if obj.due_at else ""
                        rep_label = format_repeat_label(obj.repeat, obj.repeat_days)
                        rep = f" ({rep_label})" if rep_label else ""
                        line = f" {mark}{pri} {obj.text}{due}{rep}"
                        if obj.is_overdue():
                            attr = curses.color_pair(5)
                        elif obj.done:
                            attr = curses.color_pair(1)
                        elif obj.priority == "high":
                            attr = curses.color_pair(4)
                        else:
                            attr = curses.A_NORMAL
                    else:
                        assert isinstance(obj, MarkdownItem)
                        mark = "[x]" if obj.done else "[ ]"
                        clean_title, duration = split_md_title(obj.title)
                        dur = f" ({duration})" if duration else ""
                        line = f" {mark}  {clean_title}{dur}"
                        attr = curses.color_pair(1) if obj.done else curses.A_NORMAL

                    if is_sel:
                        attr = curses.A_REVERSE | curses.A_BOLD
                    _safe_addnstr(stdscr, y, 0, line.ljust(min(max(0, split_x - 1), len(line))), max(1, split_x - 1), attr)

            # Detail pane
            if w >= 78 and items:
                _safe_vline(stdscr, split_x, 3, h - 2)
                dx = split_x + 2
                dw = max(10, w - dx - 1)
                kind, obj = items[selected]
                y = 3
                if kind == "task":
                    assert isinstance(obj, Task)
                    _safe_addnstr(stdscr, y, dx, obj.text, dw, curses.A_BOLD)
                    y += 2
                    rep_label = format_repeat_label(obj.repeat, obj.repeat_days) or "none"
                    meta = [
                        ("Status:", "DONE" if obj.done else ("OVERDUE" if obj.is_overdue() else "PENDING")),
                        ("Priority:", obj.priority),
                        ("Due:", obj.due_at or "none"),
                        ("Repeat:", rep_label),
                        ("Tags:", ", ".join(f"#{t}" for t in obj.tags) if obj.tags else "none"),
                        ("Completed:", obj.completed_at or "—"),
                    ]
                    for key, val in meta:
                        if y >= h - 2:
                            break
                        _safe_addnstr(stdscr, y, dx, f"{key:<11} {val}", dw, curses.color_pair(3))
                        y += 1
                    if obj.note and y < h - 3:
                        y += 1
                        for wrapped in textwrap.wrap(obj.note, width=dw):
                            if y >= h - 2:
                                break
                            _safe_addnstr(stdscr, y, dx, wrapped, dw)
                            y += 1
                else:
                    assert isinstance(obj, MarkdownItem)
                    clean_title, duration = split_md_title(obj.title)
                    if obj.section:
                        _safe_addnstr(stdscr, y, dx, obj.section, dw, curses.color_pair(2) | curses.A_BOLD)
                        y += 1
                    for wrapped in textwrap.wrap(clean_title, width=dw):
                        if y >= h - 2:
                            break
                        _safe_addnstr(stdscr, y, dx, wrapped, dw, curses.A_BOLD)
                        y += 1
                    if duration and y < h - 2:
                        _safe_addnstr(stdscr, y, dx, f"Estimated: {duration}", dw, curses.color_pair(3))
                        y += 1
                    y += 1
                    for detail in obj.details:
                        for wrapped in textwrap.wrap(f"- {strip_markdown(detail)}", width=dw):
                            if y >= h - 2:
                                break
                            _safe_addnstr(stdscr, y, dx, wrapped, dw)
                            y += 1

        _safe_hline(stdscr, max(0, h - 2), 0, max(1, w - 1))
        _safe_addnstr(stdscr, max(0, h - 1), 1, status_msg, max(1, w - 2), curses.A_DIM)
        stdscr.refresh()

        ch = stdscr.getch()
        if ch in (ord("q"), 27):
            break
        elif ch == ord("\t"):
            tab_idx = (tab_idx + 1) % len(tabs)
            selected = 0
            scroll = 0
            status_msg = (
                "h/l day · j/k week · [/] month · t today · a add · Tab view · q quit"
                if tab_idx == 2
                else "j/k move · Space toggle · a add · d delete · Tab view · n notify · q quit"
            )
        elif tab_idx == 2:
            if ch in (ord("h"), curses.KEY_LEFT):
                cal_date -= dt.timedelta(days=1)
            elif ch in (ord("l"), curses.KEY_RIGHT):
                cal_date += dt.timedelta(days=1)
            elif ch in (ord("k"), curses.KEY_UP):
                cal_date -= dt.timedelta(days=7)
            elif ch in (ord("j"), curses.KEY_DOWN):
                cal_date += dt.timedelta(days=7)
            elif ch == ord("["):
                m = cal_date.month - 1 or 12
                y_new = cal_date.year - (1 if cal_date.month == 1 else 0)
                cal_date = dt.date(y_new, m, min(cal_date.day, pycal.monthrange(y_new, m)[1]))
            elif ch == ord("]"):
                m = 1 if cal_date.month == 12 else cal_date.month + 1
                y_new = cal_date.year + (1 if cal_date.month == 12 else 0)
                cal_date = dt.date(y_new, m, min(cal_date.day, pycal.monthrange(y_new, m)[1]))
            elif ch == ord("t"):
                cal_date = now_local().date()
            elif ch == ord("a"):
                status_msg = _add_task_dialog(stdscr, tasks, default_date=cal_date)
        else:
            if ch in (curses.KEY_DOWN, ord("j")):
                selected += 1
            elif ch in (curses.KEY_UP, ord("k")):
                selected -= 1
            elif ch in (ord(" "), ord("\n"), curses.KEY_ENTER) and items:
                kind, obj = items[selected]
                if kind == "task":
                    assert isinstance(obj, Task)
                    for t in tasks:
                        if t.id == obj.id:
                            if not t.done and t.repeat and t.due_at:
                                t.due_at = next_occurrence(t.due_at, t.repeat, weekdays=t.repeat_days)
                                t.notified = False
                                t.completed_at = format_dt(now_local())
                                status_msg = f"Completed! Next repeat: {t.due_at}"
                            else:
                                t.done = not t.done
                                t.completed_at = format_dt(now_local()) if t.done else None
                                status_msg = f"{'Completed' if t.done else 'Reopened'}: {t.text}"
                            break
                    save_tasks(tasks)
                else:
                    assert isinstance(obj, MarkdownItem)
                    if md_path is not None:
                        set_markdown_item_done(md_path, obj.index, not obj.done)
                        status_msg = f"{'Completed' if not obj.done else 'Reopened'}: {split_md_title(obj.title)[0]}"
            elif ch == ord("a"):
                status_msg = _add_task_dialog(stdscr, tasks)
            elif ch == ord("d") and items:
                kind, obj = items[selected]
                if kind == "task":
                    assert isinstance(obj, Task)
                    ans = _prompt_line(stdscr, f"Delete '{obj.text[:35]}'? (y/N):")
                    if ans and ans.lower() in ("y", "yes"):
                        tasks = [t for t in tasks if t.id != obj.id]
                        save_tasks(tasks)
                        status_msg = f"Deleted: {obj.text}"
                    else:
                        status_msg = "Delete cancelled."
                else:
                    status_msg = "Checklist items are managed directly in your linked file."
            elif ch == ord("n") and items:
                kind, obj = items[selected]
                if kind == "task":
                    assert isinstance(obj, Task)
                    ok = send_notification("termremind", obj.text)
                else:
                    assert isinstance(obj, MarkdownItem)
                    ok = send_notification("termremind", split_md_title(obj.title)[0])
                status_msg = "Notification sent!" if ok else "Notification failed (check OS notifier)"


def launch_tui() -> int:
    if not HAS_CURSES:
        print(
            "Interactive TUI requires `curses`.\n"
            "On Windows, install it with: pip install windows-curses\n"
            "All CLI commands (`termremind today`, `list`, `completed`, `cal`, `add`, `done`) still work without it."
        )
        return 1
    curses.wrapper(_run_curses_ui)
    return 0

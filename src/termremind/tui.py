"""Interactive cross-platform curses TUI for termremind."""

from __future__ import annotations

import re
import textwrap
from typing import Optional

from .models import MarkdownItem, PRIORITIES, Task, format_dt, normalize_tags, now_local, parse_due_spec, progress_bar, strip_markdown
from .notifier import send_notification
from .storage import (
    get_linked_markdown_path,
    load_tasks,
    parse_markdown_checklist,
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


def _parse_inline_due(raw: str) -> Optional[str]:
    s = raw.strip()
    if not s:
        return None
    if re.match(r"^\d{2}:\d{2}$", s):
        return parse_due_spec(time_only=s)
    if s.startswith("+") or _REL_RE.match(s.lower()):
        return parse_due_spec(in_dur=s)
    return parse_due_spec(at=s)


def _run_curses_ui(stdscr: "curses.window") -> None:
    curses.curs_set(0)
    curses.use_default_colors()
    if curses.has_colors():
        curses.init_pair(1, curses.COLOR_GREEN, -1)   # completed
        curses.init_pair(2, curses.COLOR_CYAN, -1)    # headers
        curses.init_pair(3, curses.COLOR_YELLOW, -1)  # metadata / reminders
        curses.init_pair(4, curses.COLOR_MAGENTA, -1) # high priority / md
        curses.init_pair(5, curses.COLOR_RED, -1)     # overdue

    tabs = ["Pending", "All Tasks", "Linked MD"]
    tab_idx = 0
    filter_modes = ["all", "pending", "done"]
    filter_idx = 0
    selected = 0
    scroll = 0
    status_msg = "j/k move | Space toggle | a add | d delete | Tab view | f filter | n notify | q quit"

    while True:
        tasks = load_tasks()
        md_path = get_linked_markdown_path()
        md_items: list[MarkdownItem] = []
        if md_path is not None:
            try:
                md_items, _ = parse_markdown_checklist(md_path)
            except OSError:
                md_items = []

        items: list[tuple[str, object]] = []
        if tab_idx == 0:
            pending_tasks = [t for t in tasks if not t.done]
            pending_tasks.sort(key=lambda t: (0 if t.is_overdue() else 1, t.due_at or "9999", t.id))
            pending_md = [mi for mi in md_items if not mi.done]
            items = [("task", t) for t in pending_tasks] + [("md", mi) for mi in pending_md]
        elif tab_idx == 1:
            for t in tasks:
                if filter_modes[filter_idx] == "pending" and t.done:
                    continue
                if filter_modes[filter_idx] == "done" and not t.done:
                    continue
                items.append(("task", t))
        else:
            for mi in md_items:
                if filter_modes[filter_idx] == "pending" and mi.done:
                    continue
                if filter_modes[filter_idx] == "done" and not mi.done:
                    continue
                items.append(("md", mi))

        selected = max(0, min(selected, len(items) - 1)) if items else 0
        h, w = stdscr.getmaxyx()
        stdscr.erase()

        done_tasks = sum(1 for t in tasks if t.done)
        done_md = sum(1 for mi in md_items if mi.done)
        progress_parts: list[str] = []
        if tasks or not md_items:
            progress_parts.append(f"Tasks {progress_bar(done_tasks, len(tasks), width=12)}")
        if md_items:
            progress_parts.append(f"MD {progress_bar(done_md, len(md_items), width=12)}")
        header = f" termremind  |  {'  |  '.join(progress_parts)}  |  Filter: {filter_modes[filter_idx]}"
        stdscr.addnstr(0, 0, header, max(1, w - 1), curses.color_pair(2) | curses.A_BOLD)

        tx = 1
        for i, name in enumerate(tabs):
            label = f" [{name}] " if i == tab_idx else f"  {name}  "
            attr = (curses.A_REVERSE | curses.A_BOLD) if i == tab_idx else curses.A_DIM
            if tx < w - 1:
                stdscr.addnstr(1, tx, label, w - tx - 1, attr)
            tx += len(label) + 1

        stdscr.hline(2, 0, curses.ACS_HLINE, max(1, w - 1))

        list_h = max(3, h - 5)
        split_x = max(36, int(w * 0.56)) if w >= 78 else w - 1

        if selected < scroll:
            scroll = selected
        elif selected >= scroll + list_h:
            scroll = selected - list_h + 1

        if not items:
            if tab_idx == 2 and md_path is None:
                empty = "No Markdown file linked. Run: termremind link <path/to/file.md>"
            else:
                empty = "No items here. Press 'a' to add a task or reminder."
            stdscr.addnstr(4, 2, empty, max(1, w - 3), curses.A_DIM)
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
                    pri = "!" if obj.priority == "high" else (" " if obj.priority == "normal" else "~")
                    due = f" @{obj.due_at}" if obj.due_at else ""
                    line = f" {mark}{pri} #{obj.id} {obj.text}{due}"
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
                    prefix = " [MD]" if tab_idx == 0 else ""
                    line = f" {mark}{prefix} m{obj.index} {strip_markdown(obj.title)}"
                    attr = curses.color_pair(1) if obj.done else (curses.color_pair(2) if tab_idx == 0 else curses.A_NORMAL)

                if is_sel:
                    attr = curses.A_REVERSE | curses.A_BOLD
                stdscr.addnstr(y, 0, line.ljust(min(max(0, split_x - 1), len(line))), max(1, split_x - 1), attr)

        # Detail pane
        if w >= 78 and items:
            for ry in range(3, max(3, h - 2)):
                try:
                    stdscr.addch(ry, split_x, curses.ACS_VLINE)
                except curses.error:
                    pass
            dx = split_x + 2
            dw = max(10, w - dx - 1)
            kind, obj = items[selected]
            y = 3
            if kind == "task":
                assert isinstance(obj, Task)
                stdscr.addnstr(y, dx, f"Task #{obj.id}", dw, curses.color_pair(2) | curses.A_BOLD)
                y += 2
                for wrapped in textwrap.wrap(obj.text, width=dw):
                    if y >= h - 2:
                        break
                    stdscr.addnstr(y, dx, wrapped, dw, curses.A_BOLD)
                    y += 1
                y += 1
                meta = [
                    ("Status:", "DONE" if obj.done else ("OVERDUE" if obj.is_overdue() else "PENDING")),
                    ("Priority:", obj.priority),
                    ("Reminder:", obj.due_at or "none"),
                    ("Repeat:", obj.repeat or "none"),
                    ("Tags:", ", ".join(f"#{t}" for t in obj.tags) if obj.tags else "none"),
                    ("Created:", obj.created_at or "—"),
                ]
                for key, val in meta:
                    if y >= h - 2:
                        break
                    stdscr.addnstr(y, dx, f"{key:<10} {val}", dw, curses.color_pair(3))
                    y += 1
                if obj.note and y < h - 3:
                    y += 1
                    for wrapped in textwrap.wrap(obj.note, width=dw):
                        if y >= h - 2:
                            break
                        stdscr.addnstr(y, dx, wrapped, dw)
                        y += 1
            else:
                assert isinstance(obj, MarkdownItem)
                stdscr.addnstr(y, dx, obj.section or "Markdown Checklist", dw, curses.color_pair(2) | curses.A_BOLD)
                y += 1
                for wrapped in textwrap.wrap(strip_markdown(obj.title), width=dw):
                    if y >= h - 2:
                        break
                    stdscr.addnstr(y, dx, wrapped, dw, curses.A_BOLD)
                    y += 1
                y += 1
                for detail in obj.details:
                    for wrapped in textwrap.wrap(f"- {strip_markdown(detail)}", width=dw):
                        if y >= h - 2:
                            break
                        stdscr.addnstr(y, dx, wrapped, dw)
                        y += 1

        stdscr.hline(max(0, h - 2), 0, curses.ACS_HLINE, max(1, w - 1))
        stdscr.addnstr(max(0, h - 1), 1, status_msg, max(1, w - 2), curses.A_DIM)
        stdscr.refresh()

        ch = stdscr.getch()
        if ch in (ord("q"), 27):
            break
        elif ch in (curses.KEY_DOWN, ord("j")):
            selected += 1
        elif ch in (curses.KEY_UP, ord("k")):
            selected -= 1
        elif ch == ord("\t"):
            tab_idx = (tab_idx + 1) % len(tabs)
            selected = 0
            scroll = 0
        elif ch == ord("f"):
            filter_idx = (filter_idx + 1) % len(filter_modes)
            selected = 0
            scroll = 0
            status_msg = f"Filter: {filter_modes[filter_idx]}"
        elif ch in (ord(" "), ord("\n"), curses.KEY_ENTER) and items:
            kind, obj = items[selected]
            if kind == "task":
                assert isinstance(obj, Task)
                for t in tasks:
                    if t.id == obj.id:
                        t.done = not t.done
                        t.completed_at = format_dt(now_local()) if t.done else None
                        status_msg = f"Task #{t.id} -> {'DONE' if t.done else 'PENDING'}"
                        break
                save_tasks(tasks)
            else:
                assert isinstance(obj, MarkdownItem)
                if md_path is not None:
                    set_markdown_item_done(md_path, obj.index, not obj.done)
                    status_msg = f"m{obj.index} -> {'DONE' if not obj.done else 'PENDING'} (saved to {md_path.name})"
        elif ch == ord("a"):
            text = _prompt_line(stdscr, "New task:")
            if not text:
                continue
            when_raw = _prompt_line(stdscr, "Due (+30m, 21:00, tomorrow 09:00, or blank):")
            due_at = None
            if when_raw:
                try:
                    due_at = _parse_inline_due(when_raw)
                except ValueError as exc:
                    status_msg = f"Invalid due time: {exc}"
                    continue
            pri_raw = _prompt_line(stdscr, "Priority (low/normal/high, default normal):")
            priority = (pri_raw or "normal").lower()
            if priority not in PRIORITIES:
                priority = "normal"
            tags_raw = _prompt_line(stdscr, "Tags (comma-separated, or blank):")
            tags = normalize_tags([tags_raw]) if tags_raw else []
            next_id = max((t.id for t in tasks), default=0) + 1
            tasks.append(Task(id=next_id, text=text, due_at=due_at, priority=priority, tags=tags))
            save_tasks(tasks)
            status_msg = f"Added #{next_id}" + (f" (due {due_at})" if due_at else "")
        elif ch == ord("d") and items:
            kind, obj = items[selected]
            if kind == "task":
                assert isinstance(obj, Task)
                tasks = [t for t in tasks if t.id != obj.id]
                save_tasks(tasks)
                status_msg = f"Deleted task #{obj.id}"
            else:
                status_msg = "Edit linked Markdown items directly in your Markdown file."
        elif ch == ord("n") and items:
            kind, obj = items[selected]
            if kind == "task":
                assert isinstance(obj, Task)
                ok = send_notification(f"termremind #{obj.id}", obj.text)
            else:
                assert isinstance(obj, MarkdownItem)
                ok = send_notification("termremind checklist", strip_markdown(obj.title))
            status_msg = "Notification sent!" if ok else "Notification failed (check OS notifier)"


def launch_tui() -> int:
    if not HAS_CURSES:
        print(
            "Interactive TUI requires `curses`.\n"
            "On Windows, install it with: pip install windows-curses\n"
            "All CLI commands (`termremind today`, `list`, `add`, `done`, etc.) still work without it."
        )
        return 1
    curses.wrapper(_run_curses_ui)
    return 0

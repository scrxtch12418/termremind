"""Data models, time parsing, and recurrence helpers for termremind."""

from __future__ import annotations

import datetime as dt
import re
from dataclasses import dataclass, field
from typing import Optional

PRIORITIES = ("low", "normal", "high")
RECURRENCES = ("daily", "weekdays", "weekly")
DATETIME_FMT = "%Y-%m-%d %H:%M"

REL_TIME_RE = re.compile(r"^\+?(?:(\d+)d)?(?:(\d+)h)?(?:(\d+)m)?$")


def now_local() -> dt.datetime:
    return dt.datetime.now()


def parse_dt(value: Optional[str]) -> Optional[dt.datetime]:
    if not value:
        return None
    return dt.datetime.strptime(value, DATETIME_FMT)


def format_dt(value: dt.datetime) -> str:
    return value.strftime(DATETIME_FMT)


def parse_due_spec(
    at: Optional[str] = None,
    in_dur: Optional[str] = None,
    time_only: Optional[str] = None,
    now: Optional[dt.datetime] = None,
) -> Optional[str]:
    """Parse flexible due specifications into 'YYYY-MM-DD HH:MM' local time."""
    ref = now or now_local()

    if at:
        raw = at.strip()
        lower = raw.lower()
        if lower == "today":
            return format_dt(ref.replace(hour=21, minute=0, second=0, microsecond=0))
        if lower == "tomorrow":
            return format_dt((ref + dt.timedelta(days=1)).replace(hour=9, minute=0, second=0, microsecond=0))
        if lower.startswith("tomorrow "):
            t_part = raw.split(None, 1)[1].strip()
            t_val = dt.datetime.strptime(t_part, "%H:%M").time()
            return format_dt(dt.datetime.combine(ref.date() + dt.timedelta(days=1), t_val))
        if lower.startswith("today "):
            t_part = raw.split(None, 1)[1].strip()
            t_val = dt.datetime.strptime(t_part, "%H:%M").time()
            return format_dt(dt.datetime.combine(ref.date(), t_val))

        for fmt in (DATETIME_FMT, "%Y-%m-%dT%H:%M", "%Y-%m-%d"):
            try:
                parsed = dt.datetime.strptime(raw, fmt)
                if fmt == "%Y-%m-%d":
                    parsed = parsed.replace(hour=9, minute=0)
                return format_dt(parsed)
            except ValueError:
                continue
        raise ValueError(
            "Invalid --at value. Examples: '2027-01-15 21:00', '2027-01-15', 'tomorrow 09:00', 'today 18:30'."
        )

    if in_dur:
        s = in_dur.strip().lower().replace(" ", "")
        m = REL_TIME_RE.match(s)
        if not m or not any(m.groups()):
            raise ValueError("Invalid --in value. Examples: '30m', '2h', '1h30m', '3d'.")
        days_n = int(m.group(1) or 0)
        hours_n = int(m.group(2) or 0)
        mins_n = int(m.group(3) or 0)
        target = ref + dt.timedelta(days=days_n, hours=hours_n, minutes=mins_n)
        return format_dt(target.replace(second=0, microsecond=0))

    if time_only:
        try:
            t_val = dt.datetime.strptime(time_only.strip(), "%H:%M").time()
        except ValueError as exc:
            raise ValueError("Invalid --time value. Use 24-hour 'HH:MM', e.g. '21:00'.") from exc
        target = dt.datetime.combine(ref.date(), t_val)
        if target <= ref:
            target += dt.timedelta(days=1)
        return format_dt(target)

    return None


def next_occurrence(due_at: str, repeat: str, after: Optional[dt.datetime] = None) -> str:
    """Compute the next scheduled 'YYYY-MM-DD HH:MM' for a recurring reminder."""
    base = dt.datetime.strptime(due_at, DATETIME_FMT)
    ref = after or now_local()

    def step(d: dt.datetime) -> dt.datetime:
        if repeat == "daily":
            return d + dt.timedelta(days=1)
        if repeat == "weekly":
            return d + dt.timedelta(weeks=1)
        if repeat == "weekdays":
            nxt = d + dt.timedelta(days=1)
            while nxt.weekday() >= 5:  # Sat=5, Sun=6
                nxt += dt.timedelta(days=1)
            return nxt
        raise ValueError(f"Unknown recurrence: {repeat}")

    nxt = step(base)
    while nxt <= ref:
        nxt = step(nxt)
    return format_dt(nxt)


def normalize_tags(raw_tags: Optional[list[str]]) -> list[str]:
    if not raw_tags:
        return []
    seen: list[str] = []
    for item in raw_tags:
        for part in item.split(","):
            tag = part.strip().lstrip("#").lower()
            if tag and tag not in seen:
                seen.append(tag)
    return seen


_BOLD_RE = re.compile(r"\*\*(.+?)\*\*")
_ITALIC_RE = re.compile(r"(?<!\*)\*([^*\n]+?)\*(?!\*)")
_CODE_RE = re.compile(r"`([^`\n]+?)`")
_LINK_RE = re.compile(r"\[([^\]]+)\]\(([^)]+)\)")


def strip_markdown(text: str) -> str:
    """Remove common inline Markdown markers while keeping readable text."""
    s = _LINK_RE.sub(r"\1", text)
    s = _BOLD_RE.sub(r"\1", s)
    s = _ITALIC_RE.sub(r"\1", s)
    s = _CODE_RE.sub(r"\1", s)
    return s.strip()


def progress_bar(done: int, total: int, width: int = 20, unicode_chars: bool = True) -> str:
    if total <= 0:
        return "0/0"
    filled = int(round(width * done / total))
    if unicode_chars:
        return f"{'█' * filled}{'░' * (width - filled)}  {done}/{total}"
    return f"[{'#' * filled}{'-' * (width - filled)}] {done}/{total}"


@dataclass
class Task:
    id: int
    text: str
    done: bool = False
    priority: str = "normal"
    tags: list[str] = field(default_factory=list)
    note: str = ""
    due_at: Optional[str] = None
    repeat: Optional[str] = None
    notified: bool = False
    created_at: str = field(default_factory=lambda: format_dt(now_local()))
    completed_at: Optional[str] = None

    def is_overdue(self, now: Optional[dt.datetime] = None) -> bool:
        if self.done or not self.due_at:
            return False
        ref = now or now_local()
        due = parse_dt(self.due_at)
        return due is not None and due <= ref

    def is_due_today(self, now: Optional[dt.datetime] = None) -> bool:
        if self.done or not self.due_at:
            return False
        ref = now or now_local()
        due = parse_dt(self.due_at)
        return due is not None and due.date() == ref.date()


@dataclass
class MarkdownItem:
    index: int
    section: str
    title: str
    done: bool
    line_index: int
    details: list[str] = field(default_factory=list)


@dataclass
class AppConfig:
    linked_markdown: Optional[str] = None
    daily_time: str = "21:00"

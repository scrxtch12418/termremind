"""Data models, time parsing, and recurrence helpers for termremind."""

from __future__ import annotations

import calendar
import datetime as dt
import re
from dataclasses import dataclass, field
from typing import Optional

PRIORITIES = ("low", "normal", "high")
RECURRENCES = ("daily", "weekdays", "weekly", "biweekly", "monthly", "yearly")
DAY_NAMES = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
DAY_NAME_TO_IDX = {name: i for i, name in enumerate(DAY_NAMES)}
DATETIME_FMT = "%Y-%m-%d %H:%M"

REL_TIME_RE = re.compile(r"^\+?(?:(\d+)d)?(?:(\d+)h)?(?:(\d+)m)?$")


def now_local() -> dt.datetime:
    return dt.datetime.now()


def parse_dt(value: Optional[str]) -> Optional[dt.datetime]:
    """Parse 'YYYY-MM-DD HH:MM', returning None if empty or malformed."""
    if not value:
        return None
    try:
        return dt.datetime.strptime(value, DATETIME_FMT)
    except (ValueError, TypeError):
        return None


def format_dt(value: dt.datetime) -> str:
    return value.strftime(DATETIME_FMT)


def _parse_hhmm(raw: str, label: str = "time") -> dt.time:
    try:
        return dt.datetime.strptime(raw.strip(), "%H:%M").time()
    except ValueError as exc:
        raise ValueError(f"Invalid {label}. Use 24-hour 'HH:MM', e.g. '21:00'.") from exc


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
            t_val = _parse_hhmm(raw.split(None, 1)[1], "time after 'tomorrow'")
            return format_dt(dt.datetime.combine(ref.date() + dt.timedelta(days=1), t_val))
        if lower.startswith("today "):
            t_val = _parse_hhmm(raw.split(None, 1)[1], "time after 'today'")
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
        t_val = _parse_hhmm(time_only, "--time value")
        target = dt.datetime.combine(ref.date(), t_val)
        if target <= ref:
            target += dt.timedelta(days=1)
        return format_dt(target)

    return None


def _add_months(d: dt.datetime, months: int) -> dt.datetime:
    total = (d.month - 1) + months
    year = d.year + total // 12
    month = (total % 12) + 1
    last_day = calendar.monthrange(year, month)[1]
    return d.replace(year=year, month=month, day=min(d.day, last_day))


def _add_years(d: dt.datetime, years: int) -> dt.datetime:
    year = d.year + years
    last_day = calendar.monthrange(year, d.month)[1]
    return d.replace(year=year, day=min(d.day, last_day))


def parse_weekdays(raw: Optional[str]) -> Optional[list[int]]:
    """Parse 'mon,wed,fri' into sorted weekday ints (0=Mon..6=Sun)."""
    if not raw:
        return None
    result: list[int] = []
    for part in raw.lower().split(","):
        token = part.strip()[:3]
        if token not in DAY_NAME_TO_IDX:
            raise ValueError("Invalid weekday. Use comma-separated names like 'mon,wed,fri'.")
        idx = DAY_NAME_TO_IDX[token]
        if idx not in result:
            result.append(idx)
    return sorted(result)


def format_weekdays(days: Optional[list[int]]) -> str:
    if not days:
        return ""
    return ",".join(DAY_NAMES[d] for d in sorted(days) if 0 <= d <= 6)


def parse_date_only(raw: str) -> dt.date:
    s = raw.strip().lower()
    today = now_local().date()
    if s == "today":
        return today
    if s == "tomorrow":
        return today + dt.timedelta(days=1)
    try:
        return dt.datetime.strptime(s, "%Y-%m-%d").date()
    except ValueError as exc:
        raise ValueError("Use date format 'YYYY-MM-DD' (or 'today' / 'tomorrow').") from exc


def next_occurrence(
    due_at: str,
    repeat: str,
    after: Optional[dt.datetime] = None,
    weekdays: Optional[list[int]] = None,
) -> str:
    """Compute the next scheduled 'YYYY-MM-DD HH:MM' strictly after `after`."""
    base = parse_dt(due_at)
    if base is None:
        raise ValueError(f"Invalid due_at timestamp: {due_at!r}")
    ref = after or now_local()

    if repeat == "daily":
        delta_days = max(1, (ref.date() - base.date()).days) if ref > base else 1
        nxt = base + dt.timedelta(days=delta_days)
        while nxt <= ref:
            nxt += dt.timedelta(days=1)
        return format_dt(nxt)

    if repeat == "weekly":
        delta_weeks = max(1, (ref.date() - base.date()).days // 7) if ref > base else 1
        nxt = base + dt.timedelta(weeks=delta_weeks)
        while nxt <= ref:
            nxt += dt.timedelta(weeks=1)
        return format_dt(nxt)

    if repeat == "biweekly":
        delta_cycles = max(1, (ref.date() - base.date()).days // 14) if ref > base else 1
        nxt = base + dt.timedelta(weeks=2 * delta_cycles)
        while nxt <= ref:
            nxt += dt.timedelta(weeks=2)
        return format_dt(nxt)

    if repeat == "monthly":
        months = max(1, (ref.year - base.year) * 12 + (ref.month - base.month)) if ref > base else 1
        nxt = _add_months(base, months)
        while nxt <= ref:
            months += 1
            nxt = _add_months(base, months)
        return format_dt(nxt)

    if repeat == "yearly":
        years = max(1, ref.year - base.year) if ref > base else 1
        nxt = _add_years(base, years)
        while nxt <= ref:
            years += 1
            nxt = _add_years(base, years)
        return format_dt(nxt)

    if repeat == "weekdays":
        nxt = (
            dt.datetime.combine(ref.date(), base.time())
            if ref.date() > base.date()
            else base + dt.timedelta(days=1)
        )
        while nxt <= ref or nxt.weekday() >= 5:
            nxt += dt.timedelta(days=1)
        return format_dt(nxt)

    if repeat == "custom" and weekdays:
        allowed = set(weekdays)
        nxt = (
            dt.datetime.combine(ref.date(), base.time())
            if ref.date() > base.date()
            else base + dt.timedelta(days=1)
        )
        for _ in range(15):
            if nxt > ref and nxt.weekday() in allowed:
                return format_dt(nxt)
            nxt += dt.timedelta(days=1)
        return format_dt(nxt)

    raise ValueError(f"Unknown recurrence: {repeat}")


def task_occurs_on(task: "Task", target_date: dt.date) -> bool:
    """Return True if a pending task is due or projected to recur on target_date."""
    if task.done or not task.due_at:
        return False
    due = parse_dt(task.due_at)
    if due is None:
        return False
    start = due.date()
    if target_date == start:
        return True
    if target_date < start or not task.repeat:
        return False

    if task.repeat == "daily":
        return True
    if task.repeat == "weekdays":
        return target_date.weekday() < 5
    if task.repeat == "weekly":
        return (target_date - start).days % 7 == 0
    if task.repeat == "biweekly":
        return (target_date - start).days % 14 == 0
    if task.repeat == "monthly":
        last_day = calendar.monthrange(target_date.year, target_date.month)[1]
        return target_date.day == min(start.day, last_day)
    if task.repeat == "yearly":
        last_day = calendar.monthrange(target_date.year, target_date.month)[1]
        return target_date.month == start.month and target_date.day == min(start.day, last_day)
    if task.repeat == "custom" and task.repeat_days:
        return target_date.weekday() in task.repeat_days
    return False


def format_repeat_label(repeat: Optional[str], repeat_days: Optional[list[int]] = None) -> str:
    if not repeat:
        return ""
    if repeat == "custom" and repeat_days:
        return f"every {format_weekdays(repeat_days)}"
    return repeat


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
_TRAILING_META_RE = re.compile(r"^(.*?)\s*\*\(([^)]+)\)\*\s*$")


def strip_markdown(text: str) -> str:
    """Remove common inline Markdown markers while keeping readable text."""
    s = _LINK_RE.sub(r"\1", text)
    s = _BOLD_RE.sub(r"\1", s)
    s = _ITALIC_RE.sub(r"\1", s)
    s = _CODE_RE.sub(r"\1", s)
    return s.strip()


def split_md_title(raw_title: str) -> tuple[str, str]:
    """Extract optional trailing *(duration/meta)* tag from a checklist title."""
    m = _TRAILING_META_RE.match(raw_title.strip())
    if m:
        return strip_markdown(m.group(1)), m.group(2).strip()
    return strip_markdown(raw_title), ""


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
    repeat_days: Optional[list[int]] = None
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

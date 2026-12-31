"""Cross-platform atomic storage and optional Markdown/Obsidian checklist sync."""

from __future__ import annotations

import json
import os
import re
import stat
import sys
import tempfile
from dataclasses import asdict
from pathlib import Path
from typing import Optional

from .models import AppConfig, MarkdownItem, Task

HEADING_RE = re.compile(r"^(#{1,6})\s+(.+?)\s*$")
CHECKBOX_RE = re.compile(r"^(?P<prefix>\s*-\s*\[)(?P<mark>[ xX])(?P<suffix>\]\s+)(?P<text>.+?)\s*$")


def get_data_dir() -> Path:
    """Return OS-appropriate user data directory (overridable via TERMREMIND_HOME)."""
    override = os.environ.get("TERMREMIND_HOME")
    if override:
        return Path(override).expanduser().resolve()

    if sys.platform == "win32":
        base = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
        return Path(base) / "termremind"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "termremind"

    xdg = os.environ.get("XDG_DATA_HOME") or str(Path.home() / ".local" / "share")
    return Path(xdg) / "termremind"


def get_tasks_path() -> Path:
    return get_data_dir() / "tasks.json"


def get_config_path() -> Path:
    return get_data_dir() / "config.json"


def _atomic_write_text(path: Path, content: str) -> None:
    target = path.resolve() if path.is_symlink() else path
    target.parent.mkdir(parents=True, exist_ok=True)
    existing_mode: Optional[int] = None
    if target.exists():
        existing_mode = stat.S_IMODE(target.stat().st_mode)

    fd, tmp_name = tempfile.mkstemp(prefix=f".{target.name}.", dir=str(target.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(content)
            fh.flush()
            os.fsync(fh.fileno())
        if existing_mode is not None and sys.platform != "win32":
            os.chmod(tmp_name, existing_mode)
        os.replace(tmp_name, target)
    except Exception:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)
        raise


def load_config() -> AppConfig:
    path = get_config_path()
    if not path.exists():
        return AppConfig()
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        return AppConfig(
            linked_markdown=raw.get("linked_markdown"),
            daily_time=raw.get("daily_time", "21:00"),
        )
    except (json.JSONDecodeError, AttributeError):
        return AppConfig()


def save_config(cfg: AppConfig) -> None:
    _atomic_write_text(get_config_path(), json.dumps(asdict(cfg), indent=2) + "\n")


def load_tasks() -> list[Task]:
    path = get_tasks_path()
    if not path.exists():
        return []
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise RuntimeError(
            f"Corrupt tasks file at {path}: {exc}. Fix or move it before retrying."
        ) from exc
    if not isinstance(raw, list):
        raise RuntimeError(
            f"Corrupt tasks file at {path}: expected a JSON list. Fix or move it before retrying."
        )
    tasks: list[Task] = []
    for item in raw:
        if not isinstance(item, dict) or "id" not in item or "text" not in item:
            continue
        try:
            tid = int(item["id"])
        except (ValueError, TypeError):
            continue
        tasks.append(
            Task(
                id=tid,
                text=str(item["text"]),
                done=bool(item.get("done", False)),
                priority=str(item.get("priority", "normal")),
                tags=list(item.get("tags", [])),
                note=str(item.get("note", "")),
                due_at=item.get("due_at"),
                repeat=item.get("repeat"),
                repeat_days=list(item["repeat_days"]) if item.get("repeat_days") else None,
                notified=bool(item.get("notified", False)),
                created_at=str(item.get("created_at", "")),
                completed_at=item.get("completed_at"),
            )
        )
    return tasks


def save_tasks(tasks: list[Task]) -> None:
    payload = json.dumps([asdict(t) for t in tasks], indent=2) + "\n"
    _atomic_write_text(get_tasks_path(), payload)


def get_linked_markdown_path() -> Optional[Path]:
    cfg = load_config()
    if not cfg.linked_markdown:
        return None
    p = Path(cfg.linked_markdown).expanduser()
    return p if p.exists() else None


def load_linked_markdown_items() -> tuple[Optional[Path], list[MarkdownItem]]:
    """Load checklist items from the currently linked Markdown file, if any."""
    md_path = get_linked_markdown_path()
    if md_path is None:
        return None, []
    try:
        items, _ = parse_markdown_checklist(md_path)
        return md_path, items
    except OSError:
        return md_path, []


def parse_markdown_checklist(path: Path) -> tuple[list[MarkdownItem], list[str]]:
    """Parse top-level `- [ ]` / `- [x]` items from any Markdown/Obsidian file."""
    if not path.exists():
        raise FileNotFoundError(f"Markdown file not found: {path}")

    lines = path.read_text(encoding="utf-8").splitlines()
    items: list[MarkdownItem] = []
    current_section = ""
    current_item: Optional[MarkdownItem] = None

    for idx, line in enumerate(lines):
        hm = HEADING_RE.match(line)
        if hm:
            current_section = hm.group(2).strip()
            current_item = None
            continue

        cm = CHECKBOX_RE.match(line)
        if cm:
            leading_spaces = len(line) - len(line.lstrip(" "))
            if leading_spaces == 0:
                current_item = MarkdownItem(
                    index=len(items) + 1,
                    section=current_section,
                    title=cm.group("text").strip(),
                    done=cm.group("mark").lower() == "x",
                    line_index=idx,
                )
                items.append(current_item)
                continue

        if current_item is not None:
            stripped = line.strip()
            if line.startswith(("  - ", "\t- ", "  * ", "\t* ")):
                current_item.details.append(stripped[2:].strip())
            elif line.startswith("#") or line.startswith("---"):
                current_item = None

    return items, lines


def set_markdown_item_done(path: Path, item_index: int, done: bool) -> MarkdownItem:
    items, lines = parse_markdown_checklist(path)
    target = next((it for it in items if it.index == item_index), None)
    if not target:
        raise ValueError(f"Markdown checklist item m{item_index} not found in {path}")

    mark = "x" if done else " "
    line = lines[target.line_index]
    lines[target.line_index] = re.sub(r"^(\s*-\s*\[)[ xX](\])", rf"\g<1>{mark}\g<2>", line, count=1)
    _atomic_write_text(path, "\n".join(lines) + "\n")
    target.done = done
    return target

"""Unit tests for termremind."""

from __future__ import annotations

import datetime as dt
import json
from pathlib import Path
from unittest import mock

import pytest

from termremind import cli, notifier, storage
from termremind.models import Task, next_occurrence, normalize_tags, parse_due_spec, strip_markdown


@pytest.fixture()
def isolated_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("TERMREMIND_HOME", str(tmp_path))
    return tmp_path


def test_parse_due_spec_relative_and_absolute() -> None:
    now = dt.datetime(2026, 12, 30, 10, 0)
    assert parse_due_spec(in_dur="45m", now=now) == "2026-12-30 10:45"
    assert parse_due_spec(in_dur="1h30m", now=now) == "2026-12-30 11:30"
    assert parse_due_spec(in_dur="2d", now=now) == "2027-01-01 10:00"
    assert parse_due_spec(time_only="21:00", now=now) == "2026-12-30 21:00"
    assert parse_due_spec(time_only="09:00", now=now) == "2026-12-31 09:00"
    assert parse_due_spec(at="tomorrow 08:15", now=now) == "2026-12-31 08:15"
    assert parse_due_spec(at="today 18:30", now=now) == "2026-12-30 18:30"
    assert parse_due_spec(at="2027-02-01", now=now) == "2027-02-01 09:00"
    assert parse_due_spec(at="2027-02-01 14:20", now=now) == "2027-02-01 14:20"

    with pytest.raises(ValueError):
        parse_due_spec(in_dur="invalid")
    with pytest.raises(ValueError):
        parse_due_spec(time_only="25:99")


def test_next_occurrence_recurrences() -> None:
    # 2026-12-30 is Wednesday
    assert next_occurrence("2026-12-30 09:00", "daily", after=dt.datetime(2026, 12, 30, 9, 1)) == "2026-12-31 09:00"
    assert next_occurrence("2026-12-30 09:00", "weekly", after=dt.datetime(2026, 12, 30, 9, 1)) == "2027-01-06 09:00"
    # Friday -> Monday on weekdays
    assert next_occurrence("2027-01-01 09:00", "weekdays", after=dt.datetime(2027, 1, 1, 9, 1)) == "2027-01-04 09:00"


def test_normalize_tags() -> None:
    assert normalize_tags(["#Work, study", "WORK", "linux"]) == ["work", "study", "linux"]
    assert normalize_tags(None) == []


def test_cli_crud_and_recurrence(isolated_home: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["add", "Ship v1 release", "--priority", "high", "-t", "dev,oss", "--in", "2h"]) == 0
    assert cli.main(["add", "Daily review", "--at", "2027-01-01 21:00", "--repeat", "daily"]) == 0

    tasks = storage.load_tasks()
    assert len(tasks) == 2
    assert tasks[0].priority == "high"
    assert tasks[0].tags == ["dev", "oss"]
    assert tasks[1].repeat == "daily"

    assert cli.main(["edit", "1", "--text", "Ship v1.0 release", "-t", "release"]) == 0
    assert storage.load_tasks()[0].text == "Ship v1.0 release"
    assert storage.load_tasks()[0].tags == ["release"]

    assert cli.main(["done", "1"]) == 0
    assert storage.load_tasks()[0].done is True
    assert cli.main(["undo", "1"]) == 0
    assert storage.load_tasks()[0].done is False

    # Completing recurring task advances due date instead of closing it permanently.
    assert cli.main(["done", "2"]) == 0
    rec = storage.load_tasks()[1]
    assert rec.done is False
    assert rec.notified is False

    assert cli.main(["search", "v1.0"]) == 0
    assert "Ship v1.0 release" in capsys.readouterr().out

    assert cli.main(["done", "1"]) == 0
    assert cli.main(["clear-done"]) == 0
    assert len(storage.load_tasks()) == 1

    assert cli.main(["rm", "2"]) == 0
    assert storage.load_tasks() == []


def test_export_json_and_markdown(isolated_home: Path) -> None:
    assert cli.main(["add", "Write docs", "-t", "oss"]) == 0
    out_json = isolated_home / "export.json"
    out_md = isolated_home / "export.md"
    assert cli.main(["export", "--format", "json", "--out", str(out_json)]) == 0
    assert cli.main(["export", "--format", "markdown", "--out", str(out_md)]) == 0
    data = json.loads(out_json.read_text(encoding="utf-8"))
    assert data[0]["text"] == "Write docs"
    assert "- [ ] Write docs (#oss)" in out_md.read_text(encoding="utf-8")


def test_markdown_checklist_sync(isolated_home: Path, tmp_path: Path) -> None:
    md_file = tmp_path / "roadmap.md"
    md_file.write_text(
        "# Study Plan\n\n"
        "## Week 1\n"
        "- [ ] Read chapter 1\n"
        "  - Take notes\n"
        "- [x] Install tools\n",
        encoding="utf-8",
    )
    assert cli.main(["link", str(md_file)]) == 0
    items, _ = storage.parse_markdown_checklist(md_file)
    assert len(items) == 2
    assert items[0].section == "Week 1"
    assert items[0].details == ["Take notes"]
    assert items[1].done is True

    assert cli.main(["done", "m1"]) == 0
    assert "- [x] Read chapter 1" in md_file.read_text(encoding="utf-8")
    assert cli.main(["undo", "m1"]) == 0
    assert "- [ ] Read chapter 1" in md_file.read_text(encoding="utf-8")

    assert cli.main(["unlink"]) == 0
    assert storage.get_linked_markdown_path() is None


def test_notify_fires_due_task_once_and_advances_recurring(isolated_home: Path) -> None:
    past = "2020-01-01 09:00"
    storage.save_tasks([
        Task(id=1, text="One-shot due", due_at=past),
        Task(id=2, text="Recurring due", due_at=past, repeat="daily"),
        Task(id=3, text="Future task", due_at="2099-01-01 09:00"),
    ])

    with mock.patch.object(cli, "send_notification", return_value=True) as mocked:
        assert cli.main(["notify"]) == 0
        assert mocked.call_count == 2

    updated = {t.id: t for t in storage.load_tasks()}
    assert updated[1].notified is True
    assert updated[2].notified is False
    assert updated[2].due_at != past
    assert updated[3].notified is False

    # Second run should not re-notify task 1.
    with mock.patch.object(cli, "send_notification", return_value=True) as mocked:
        assert cli.main(["notify"]) == 0
        assert mocked.call_count == 0


def test_notifier_linux_uses_notify_send_safely() -> None:
    fake_res = mock.Mock(returncode=0)
    with mock.patch("termremind.notifier.shutil.which", return_value="/usr/bin/notify-send"), \
         mock.patch("termremind.notifier.subprocess.run", return_value=fake_res) as run_mock:
        assert notifier._notify_linux("Title", "$(rm -rf /)", "normal") is True
        called_cmd = run_mock.call_args.args[0]
        assert called_cmd[0] == "/usr/bin/notify-send"
        assert "--" in called_cmd
        assert "$(rm -rf /)" in called_cmd


def test_strip_markdown_and_today_view(isolated_home: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert strip_markdown("**Day 1** *(60-90m)* `cmd` [link](https://example.com)") == "Day 1 (60-90m) cmd link"
    md_file = tmp_path / "plan.md"
    md_file.write_text(
        "## Week 1\n"
        "- [ ] **Step 1 — Setup** *(45m)*\n"
        "  - **Lab:** Install tools\n"
        "  - **Done when:** Everything works\n",
        encoding="utf-8",
    )
    assert cli.main(["link", str(md_file)]) == 0
    assert cli.main(["today"]) == 0
    out = capsys.readouterr().out
    assert "Step 1 — Setup" in out
    assert "45m" in out
    assert "*(45m)*" not in out
    assert "0/0" not in out


def test_notifier_windows_passes_env_vars_no_shell_injection() -> None:
    fake_res = mock.Mock(returncode=0)
    with mock.patch("termremind.notifier.shutil.which", return_value="powershell.exe"), \
         mock.patch("termremind.notifier.subprocess.run", return_value=fake_res) as run_mock:
        assert notifier._notify_windows("A & <B>", 'Line "1"') is True
        env = run_mock.call_args.kwargs["env"]
        assert env["TERMREMIND_TITLE"] == "A & <B>"
        assert env["TERMREMIND_BODY"] == 'Line "1"'

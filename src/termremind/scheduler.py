"""Cross-platform background timer setup (systemd user timers, Windows schtasks, macOS launchd)."""

from __future__ import annotations

import datetime as dt
import os
import plistlib
import shutil
import subprocess
import sys
from pathlib import Path

from .storage import get_data_dir

LINUX_DAILY_SERVICE = "termremind-daily.service"
LINUX_DAILY_TIMER = "termremind-daily.timer"
LINUX_CHECK_SERVICE = "termremind-reminders.service"
LINUX_CHECK_TIMER = "termremind-reminders.timer"

WIN_DAILY_TASK = "TermRemindDaily"
WIN_CHECK_TASK = "TermRemindCheck"

MAC_DAILY_LABEL = "io.termremind.daily"
MAC_CHECK_LABEL = "io.termremind.check"


def _validate_hhmm(daily_time: str) -> dt.time:
    try:
        return dt.datetime.strptime(daily_time.strip(), "%H:%M").time()
    except ValueError as exc:
        raise ValueError("Use 24-hour HH:MM format, e.g. '21:00'.") from exc


def _systemd_user_dir() -> Path:
    xdg = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(xdg) / "systemd" / "user"


def _launch_agents_dir() -> Path:
    return Path.home() / "Library" / "LaunchAgents"


def _python_runner(gui: bool = False) -> str:
    if sys.platform == "win32" and gui:
        pyw = Path(sys.executable).with_name("pythonw.exe")
        if pyw.exists():
            return str(pyw)
    return sys.executable


# ---------------------------------------------------------------------------
# Linux: systemd --user
# ---------------------------------------------------------------------------

def _install_linux(t: dt.time) -> str:
    if not shutil.which("systemctl"):
        raise RuntimeError("systemctl not found. On non-systemd Linux, schedule `termremind notify` via cron.")

    unit_dir = _systemd_user_dir()
    unit_dir.mkdir(parents=True, exist_ok=True)
    py = _python_runner()
    uid = os.getuid()
    hhmm = t.strftime("%H:%M")
    data_dir = get_data_dir()

    daily_service = f"""[Unit]
Description=termremind daily digest notification

[Service]
Type=oneshot
Environment=DISPLAY=:0
Environment=XDG_RUNTIME_DIR=/run/user/{uid}
Environment=DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/{uid}/bus
Environment=TERMREMIND_HOME={data_dir}
ExecStart={py} -m termremind notify --daily
"""
    daily_timer = f"""[Unit]
Description=Run termremind daily digest at {hhmm}

[Timer]
OnCalendar=*-*-* {hhmm}:00
Persistent=true

[Install]
WantedBy=timers.target
"""
    check_service = f"""[Unit]
Description=termremind due reminder checker

[Service]
Type=oneshot
Environment=DISPLAY=:0
Environment=XDG_RUNTIME_DIR=/run/user/{uid}
Environment=DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/{uid}/bus
Environment=TERMREMIND_HOME={data_dir}
ExecStart={py} -m termremind notify
"""
    check_timer = """[Unit]
Description=Check termremind due reminders every minute

[Timer]
OnCalendar=*:*:00
AccuracySec=10s

[Install]
WantedBy=timers.target
"""
    (unit_dir / LINUX_DAILY_SERVICE).write_text(daily_service, encoding="utf-8")
    (unit_dir / LINUX_DAILY_TIMER).write_text(daily_timer, encoding="utf-8")
    (unit_dir / LINUX_CHECK_SERVICE).write_text(check_service, encoding="utf-8")
    (unit_dir / LINUX_CHECK_TIMER).write_text(check_timer, encoding="utf-8")

    for cmd in (
        ["systemctl", "--user", "daemon-reload"],
        ["systemctl", "--user", "enable", "--now", LINUX_DAILY_TIMER, LINUX_CHECK_TIMER],
    ):
        res = subprocess.run(cmd, capture_output=True, text=True)
        if res.returncode != 0:
            raise RuntimeError(f"Command failed: {' '.join(cmd)}\n{res.stderr.strip()}")

    return f"Enabled systemd user timers (daily digest at {hhmm}, due check every minute)."


def _remove_linux() -> str:
    subprocess.run(
        ["systemctl", "--user", "disable", "--now", LINUX_DAILY_TIMER, LINUX_CHECK_TIMER],
        capture_output=True,
        text=True,
    )
    unit_dir = _systemd_user_dir()
    for name in (LINUX_DAILY_SERVICE, LINUX_DAILY_TIMER, LINUX_CHECK_SERVICE, LINUX_CHECK_TIMER):
        p = unit_dir / name
        if p.exists():
            p.unlink()
    subprocess.run(["systemctl", "--user", "daemon-reload"], capture_output=True, text=True)
    return "Stopped and removed termremind systemd user timers."


def _status_linux() -> str:
    res = subprocess.run(
        ["systemctl", "--user", "list-timers", "--all", "termremind-*"],
        capture_output=True,
        text=True,
    )
    return res.stdout.strip() or "No termremind timers installed. Run: termremind install-timer --time 21:00"


# ---------------------------------------------------------------------------
# Windows: schtasks
# ---------------------------------------------------------------------------

def _install_windows(t: dt.time) -> str:
    py = _python_runner(gui=True)
    hhmm = t.strftime("%H:%M")

    cmds = [
        [
            "schtasks", "/Create", "/F",
            "/TN", WIN_DAILY_TASK,
            "/SC", "DAILY",
            "/ST", hhmm,
            "/TR", f'"{py}" -m termremind notify --daily',
        ],
        [
            "schtasks", "/Create", "/F",
            "/TN", WIN_CHECK_TASK,
            "/SC", "MINUTE",
            "/MO", "1",
            "/TR", f'"{py}" -m termremind notify',
        ],
    ]
    for cmd in cmds:
        res = subprocess.run(cmd, capture_output=True, text=True)
        if res.returncode != 0:
            raise RuntimeError(f"schtasks failed: {res.stderr.strip() or res.stdout.strip()}")

    return f"Created Windows Scheduled Tasks (daily digest at {hhmm}, due check every minute)."


def _remove_windows() -> str:
    for name in (WIN_DAILY_TASK, WIN_CHECK_TASK):
        subprocess.run(["schtasks", "/Delete", "/F", "/TN", name], capture_output=True, text=True)
    return "Removed Windows Scheduled Tasks (TermRemindDaily, TermRemindCheck)."


def _status_windows() -> str:
    parts: list[str] = []
    for name in (WIN_DAILY_TASK, WIN_CHECK_TASK):
        res = subprocess.run(
            ["schtasks", "/Query", "/TN", name, "/FO", "LIST"],
            capture_output=True,
            text=True,
        )
        if res.returncode == 0:
            parts.append(res.stdout.strip())
    return "\n\n".join(parts) or "No termremind scheduled tasks installed. Run: termremind install-timer --time 21:00"


# ---------------------------------------------------------------------------
# macOS: launchd LaunchAgents
# ---------------------------------------------------------------------------

def _install_macos(t: dt.time) -> str:
    agent_dir = _launch_agents_dir()
    agent_dir.mkdir(parents=True, exist_ok=True)
    py = _python_runner()

    daily_plist = agent_dir / f"{MAC_DAILY_LABEL}.plist"
    check_plist = agent_dir / f"{MAC_CHECK_LABEL}.plist"

    daily_cfg = {
        "Label": MAC_DAILY_LABEL,
        "ProgramArguments": [py, "-m", "termremind", "notify", "--daily"],
        "StartCalendarInterval": {"Hour": t.hour, "Minute": t.minute},
        "EnvironmentVariables": {"TERMREMIND_HOME": str(get_data_dir())},
    }
    check_cfg = {
        "Label": MAC_CHECK_LABEL,
        "ProgramArguments": [py, "-m", "termremind", "notify"],
        "StartInterval": 60,
        "EnvironmentVariables": {"TERMREMIND_HOME": str(get_data_dir())},
    }
    daily_plist.write_bytes(plistlib.dumps(daily_cfg))
    check_plist.write_bytes(plistlib.dumps(check_cfg))

    for p in (daily_plist, check_plist):
        subprocess.run(["launchctl", "unload", str(p)], capture_output=True, text=True)
        res = subprocess.run(["launchctl", "load", str(p)], capture_output=True, text=True)
        if res.returncode != 0:
            raise RuntimeError(f"launchctl load failed for {p}: {res.stderr.strip()}")

    return f"Loaded macOS LaunchAgents (daily digest at {t.strftime('%H:%M')}, due check every minute)."


def _remove_macos() -> str:
    agent_dir = _launch_agents_dir()
    for label in (MAC_DAILY_LABEL, MAC_CHECK_LABEL):
        p = agent_dir / f"{label}.plist"
        if p.exists():
            subprocess.run(["launchctl", "unload", str(p)], capture_output=True, text=True)
            p.unlink()
    return "Unloaded and removed termremind macOS LaunchAgents."


def _status_macos() -> str:
    res = subprocess.run(["launchctl", "list"], capture_output=True, text=True)
    lines = [ln for ln in res.stdout.splitlines() if "termremind" in ln]
    return "\n".join(lines) or "No termremind LaunchAgents loaded. Run: termremind install-timer --time 21:00"


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def install_timer(daily_time: str = "21:00") -> str:
    t = _validate_hhmm(daily_time)
    if sys.platform == "win32":
        return _install_windows(t)
    if sys.platform == "darwin":
        return _install_macos(t)
    return _install_linux(t)


def remove_timer() -> str:
    if sys.platform == "win32":
        return _remove_windows()
    if sys.platform == "darwin":
        return _remove_macos()
    return _remove_linux()


def timer_status() -> str:
    if sys.platform == "win32":
        return _status_windows()
    if sys.platform == "darwin":
        return _status_macos()
    return _status_linux()

"""Cross-platform native desktop notifications (Linux, macOS, Windows)."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys


def _notify_linux(title: str, body: str, urgency: str) -> bool:
    notify_bin = shutil.which("notify-send")
    if not notify_bin:
        print(f"[termremind] {title}\n{body}")
        return False

    env = os.environ.copy()
    if hasattr(os, "getuid"):
        uid = os.getuid()
        env.setdefault("XDG_RUNTIME_DIR", f"/run/user/{uid}")
        env.setdefault("DBUS_SESSION_BUS_ADDRESS", f"unix:path=/run/user/{uid}/bus")
    env.setdefault("DISPLAY", ":0")

    res = subprocess.run(
        [
            notify_bin,
            "--app-name=termremind",
            f"--urgency={urgency}",
            "--expire-time=15000",
            "--",
            title,
            body,
        ],
        env=env,
        capture_output=True,
        text=True,
    )
    return res.returncode == 0


def _notify_macos(title: str, body: str) -> bool:
    osascript = shutil.which("osascript")
    if not osascript:
        print(f"[termremind] {title}\n{body}")
        return False

    # Pass title/body via argv so quotes or special chars cannot inject AppleScript.
    script = (
        "on run argv\n"
        "  display notification (item 2 of argv) with title (item 1 of argv)\n"
        "end run\n"
    )
    res = subprocess.run(
        [osascript, "-e", script, "--", title, body],
        capture_output=True,
        text=True,
    )
    return res.returncode == 0


def _notify_windows(title: str, body: str) -> bool:
    ps = shutil.which("powershell.exe") or shutil.which("powershell")
    if not ps:
        print(f"[termremind] {title}\n{body}")
        return False

    # Values are passed through environment variables and XML-escaped inside PowerShell.
    ps_script = r"""
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Security | Out-Null
$t = [System.Security.SecurityElement]::Escape($env:TERMREMIND_TITLE)
$b = [System.Security.SecurityElement]::Escape($env:TERMREMIND_BODY)
try {
    [Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] | Out-Null
    [Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom.XmlDocument, ContentType = WindowsRuntime] | Out-Null
    $xml = New-Object Windows.Data.Xml.Dom.XmlDocument
    $xml.LoadXml("<toast><visual><binding template='ToastGeneric'><text>$t</text><text>$b</text></binding></visual></toast>")
    $toast = [Windows.UI.Notifications.ToastNotification]::new($xml)
    $notifier = [Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier('termremind')
    $notifier.Show($toast)
} catch {
    Add-Type -AssemblyName System.Windows.Forms | Out-Null
    Add-Type -AssemblyName System.Drawing | Out-Null
    $n = New-Object System.Windows.Forms.NotifyIcon
    $n.Icon = [System.Drawing.SystemIcons]::Information
    $n.Visible = $true
    $n.BalloonTipTitle = $env:TERMREMIND_TITLE
    $n.BalloonTipText = $env:TERMREMIND_BODY
    $n.ShowBalloonTip(10000)
    Start-Sleep -Seconds 2
    $n.Dispose()
}
"""
    env = os.environ.copy()
    env["TERMREMIND_TITLE"] = title
    env["TERMREMIND_BODY"] = body

    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    res = subprocess.run(
        [ps, "-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden", "-Command", ps_script],
        env=env,
        capture_output=True,
        text=True,
        creationflags=creationflags,
    )
    return res.returncode == 0


def send_notification(title: str, body: str, urgency: str = "normal") -> bool:
    """Send a native desktop notification on Linux, macOS, or Windows."""
    if sys.platform == "win32":
        return _notify_windows(title, body)
    if sys.platform == "darwin":
        return _notify_macos(title, body)
    return _notify_linux(title, body, urgency)

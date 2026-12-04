#!/usr/bin/env python3
"""Tray indicator for the backup timers, Codes, release keys and flash drives.

The icon badge shows the worst job state. A left click opens the status
window. The menu holds every action one click away.
"""

from __future__ import annotations

import os
import signal
import subprocess
import sys
from pathlib import Path

from PyQt6.QtCore import QLockFile, QObject, QProcess, QTimer
from PyQt6.QtGui import QAction, QIcon
from PyQt6.QtWidgets import QApplication, QMenu, QSystemTrayIcon

from tray_flash import Copier, FlashDialog
from tray_jobs import JOBS, LABELS, State, ago, load_jobs, start_job, summary, worst
from tray_ui import KeyDialog, SessionsDialog, StatusWindow, badge_icon, tray_icon

HERE = Path(__file__).resolve().parent
KEY_SCRIPT = HERE / "codes" / "key.py"
RELEASE_KEYS = HERE / "release-keys.sh"
RC_RESUME = HERE.parent / "rc-resume.sh"
ALIASES = HERE.parent.parent / "config" / "zsh" / "aliases.zsh"
STAGED_DIR = "/hdd/drive/Backups/staged"
LOCK_PATH = Path(os.environ.get("XDG_RUNTIME_DIR", "/tmp")) / "backup-tray.lock"
IDLE_REFRESH_MS = 60_000
BUSY_REFRESH_MS = 2_000
AFTER_START_MS = 1_000
FLASH_POLL_MS = 15_000
NOTIFY_MS = 8_000
REPLACE_WAIT_MS = 5_000
SIGNAL_POLL_MS = 500
FALLBACK_ICON_THEME = "breeze"
CANCELED_MARKER = "input canceled"


def open_terminal(*command: str) -> None:
    """Run a command in a new terminal window, outside any tmux session."""
    env = dict(os.environ)
    env.pop("TMUX", None)
    subprocess.Popen(["alacritty", "-e", *command], env=env)


def _last_line(process: QProcess, code: int) -> str:
    error = bytes(process.readAllStandardError()).decode(errors="replace").strip()
    return error.splitlines()[-1] if error else f"exit code {code}"


class Tray(QObject):
    def __init__(self) -> None:
        super().__init__()
        self.jobs = load_jobs()
        self.icon = QSystemTrayIcon(tray_icon(worst(self.jobs)))
        self.icon.activated.connect(self._activated)
        self.window: StatusWindow | None = None
        self.dialogs: dict[str, object] = {}
        self.copier = Copier(self.notify)
        self.menu = QMenu()
        self.rows = {key: self._action(label, lambda _=False, k=key: self.open_job(k))
                     for key, label in JOBS}
        self._build_menu()
        self.icon.setContextMenu(self.menu)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.refresh)
        self.flash_timer = QTimer(self)
        self.flash_timer.timeout.connect(self.copier.poll)

    def start(self) -> None:
        self.refresh()
        self.icon.show()
        self.copier.poll()
        self.flash_timer.start(FLASH_POLL_MS)

    def _action(self, text: str, slot, icon: str = "") -> QAction:
        action = QAction(QIcon.fromTheme(icon), text, self.menu)
        action.triggered.connect(slot)
        return action

    def _build_menu(self) -> None:
        menu = self.menu
        menu.addActions(list(self.rows.values()))
        entries = [
            ("Run all now", self.run_all, "media-playback-start"), None, "Codes",
            ("Unlock Codes…", lambda: self.run_codes("open"), "object-unlocked"),
            ("Seal Codes", lambda: self.run_codes("seal"), "object-locked"), "Keys",
            ("Release key…", lambda: self.open_key(document=False), "view-certificate"),
            ("Document key…", lambda: self.open_key(document=True), "document-sign"), None,
            ("Copy to flash drive…", self.show_flash, "drive-removable-media-usb"),
            ("Resume lost sessions…", self.show_sessions, "view-refresh"),
            ("Open Backups folder", lambda: subprocess.Popen(["xdg-open", STAGED_DIR]), "folder-open"),
            None,
            ("Update system and server…",
             lambda: open_terminal("zsh", "-c", f"source {ALIASES}; update -s"),
             "system-software-update"),
            ("Quit", QApplication.quit, "application-exit"),
        ]
        for entry in entries:
            if entry is None:
                menu.addSeparator()
            elif isinstance(entry, str):
                menu.addSection(entry)
            else:
                menu.addAction(self._action(*entry))

    def refresh(self) -> None:
        """Update in place on a timer: a tray menu changed while it opens shows the change late."""
        self.jobs = load_jobs()
        state = worst(self.jobs)
        self.icon.setIcon(tray_icon(state))
        self.icon.setToolTip(summary(self.jobs))
        for job in self.jobs:
            meta = {State.RUNNING: "running…", State.NEVER: "never run",
                    State.FAILED: f"failed {ago(job.last_run)}"}.get(job.state, ago(job.last_run))
            row = self.rows[job.key]
            row.setText(f"{job.label} ({meta})")
            row.setIcon(badge_icon(job.state))
        window_open = self.window is not None and self.window.isVisible()
        if window_open:
            self.window.show_jobs(self.jobs)
        busy = state is State.RUNNING or window_open
        self.timer.start(BUSY_REFRESH_MS if busy else IDLE_REFRESH_MS)

    def notify(self, title: str, body: str, is_error: bool = False) -> None:
        kind = QSystemTrayIcon.MessageIcon.Critical if is_error else QSystemTrayIcon.MessageIcon.Information
        self.icon.showMessage(title, body, kind, NOTIFY_MS)

    def _activated(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        if reason == QSystemTrayIcon.ActivationReason.Trigger:
            failed = next((job.key for job in self.jobs if job.state is State.FAILED), JOBS[0][0])
            self.open_job(failed)

    def open_job(self, key: str) -> None:
        if self.window is None:
            self.window = StatusWindow(self.jobs)
            self.window.run_requested.connect(self.run_job)
        self.window.open_job(key)
        self.refresh()

    def _started(self, title: str, body: str) -> None:
        self.notify(title, body)
        QTimer.singleShot(AFTER_START_MS, self.refresh)

    def run_job(self, key: str) -> None:
        start_job(key)
        self._started(f"{LABELS[key]} started", "The tab updates when it finishes.")

    def run_all(self) -> None:
        for key, _ in JOBS:
            start_job(key)
        self._started("All three started", "Their rows turn blue while they run.")

    def run_codes(self, mode: str) -> None:
        process = QProcess(self)

        def finished(code: int, _status: QProcess.ExitStatus) -> None:
            line = _last_line(process, code)
            if code == 0 and mode == "seal":
                self.notify("Codes sealed", "The bundle was replaced.")
            elif code != 0 and CANCELED_MARKER not in line:
                self.notify(f"Codes not {'sealed' if mode == 'seal' else 'unlocked'}", line, True)

        process.finished.connect(finished)
        process.start(sys.executable, [str(KEY_SCRIPT), mode])

    def open_key(self, document: bool) -> None:
        dialog = KeyDialog(document)
        if dialog.exec() and (name := dialog.selected()):
            open_terminal(str(RELEASE_KEYS), "open", name)
            self.notify("Terminal opened",
                        "Enter the passphrase there. Closing the terminal deletes the key from RAM.")

    def _show_dialog(self, name: str, make) -> None:
        dialog = self.dialogs.get(name)
        if dialog is None or not dialog.isVisible():
            dialog = self.dialogs[name] = make()
        dialog.show()
        dialog.raise_()
        dialog.activateWindow()

    def show_flash(self) -> None:
        self._show_dialog("flash", lambda: FlashDialog(self.copier))

    def show_sessions(self) -> None:
        self._show_dialog("sessions", lambda: SessionsDialog(RC_RESUME, self.resume_sessions))

    def resume_sessions(self, uuids: list[str]) -> None:
        process = QProcess(self)

        def finished(code: int, _status: QProcess.ExitStatus) -> None:
            if code == 0:
                self.notify("Resumed", "They appear in claude.ai/code within a minute.")
            else:
                self.notify("Resume failed", _last_line(process, code), True)

        process.finished.connect(finished)
        process.start(str(RC_RESUME), uuids)


def use_icon_theme() -> None:
    """Find the system icon theme outside a KDE session too, e.g. when Qt runs offscreen."""
    data_dirs = os.environ.get("XDG_DATA_DIRS") or "/usr/local/share:/usr/share"
    icon_dirs = [str(Path(path, "icons")) for path in data_dirs.split(":") if path]
    QIcon.setThemeSearchPaths([*QIcon.themeSearchPaths(), *icon_dirs])
    QIcon.setFallbackThemeName(FALLBACK_ICON_THEME)


def replace_running(lock: QLockFile) -> bool:
    """Stop the tray that holds the lock, so a second launch restarts it."""
    is_known, pid, _host, _app = lock.getLockInfo()
    if is_known and pid > 0:
        try:
            os.kill(pid, signal.SIGTERM)
        except ProcessLookupError:
            lock.removeStaleLockFile()
    return lock.tryLock(REPLACE_WAIT_MS)


def main() -> int:
    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)
    signal.signal(signal.SIGTERM, lambda *_: app.quit())
    # Python handles signals only between bytecodes, so wake it while Qt idles
    wake = QTimer()
    wake.start(SIGNAL_POLL_MS)
    wake.timeout.connect(lambda: None)
    use_icon_theme()
    lock = QLockFile(str(LOCK_PATH))
    if not lock.tryLock(0) and not replace_running(lock):
        print("the running backup tray did not quit", file=sys.stderr)
        return 1
    tray = Tray()
    tray.start()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())

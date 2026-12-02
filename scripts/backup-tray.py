#!/usr/bin/env python3
"""Tray indicator for the three backup timers.

Hover shows the newest backup date. Click opens a frameless popup with text
status and a refresh icon beside each backup.

This is the PyQt5 version that previously opened successfully. The only change
from that version is the removal of WA_DeleteOnClose, which caused the
RuntimeError when the tray still held a reference to a closed popup.
"""

import json
import os
import subprocess
import sys
from datetime import datetime

from PyQt5.QtCore import QObject, QPointF, QProcess, QRectF, Qt, QTimer
from PyQt5.QtGui import QColor, QCursor, QIcon, QPainter, QPen, QPixmap
from PyQt5.QtWidgets import (
    QAction,
    QApplication,
    QDialog,
    QDialogButtonBox,
    QFrame,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QPlainTextEdit,
    QPushButton,
    QStyle,
    QSystemTrayIcon,
    QTabWidget,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

STATUS_DIR = "/hdd/backup-staging/status"
NAMES = ("conspectus", "dotfiles", "stage")
SCRIPTS = {
    "conspectus": "/home/rad1an/dotfiles/scripts/backup-conspectus.sh",
    "dotfiles": "/home/rad1an/dotfiles/scripts/backup-dotfiles.sh",
    "stage": "/home/rad1an/dotfiles/scripts/backup-stage.sh",
}
RUNNER = "/home/rad1an/dotfiles/scripts/run-backup.sh"
BUNDLE = "/hdd/drive/Backups/codes-backup.tar"
UNLOCK_DIR = "/tmp/codes-unlock"
FLASH_SCRIPT = "/home/rad1an/dotfiles/scripts/copy-backups-to-drive.sh"
FLASH_CONFIG = os.path.join(
    os.environ.get("XDG_CONFIG_HOME", os.path.expanduser("~/.config")),
    "backup", "flash-drives.json",
)
MODE = os.environ.get("BACKUP_POPUP_MODE", "popup")

BADGE_COLORS = {"ok": "#2e9e5b", "error": "#d23f3f", "warn": "#888888"}
DOC_LINE = QColor("#ffffff")
DOC_PEN_W = 1.0


def _render_icon(level, scale):
    pix = QPixmap(32 * scale, 32 * scale)
    pix.setDevicePixelRatio(scale)
    pix.fill(QColor(0, 0, 0, 0))       # everything default-transparent

    p = QPainter(pix)
    p.setRenderHint(QPainter.Antialiasing, True)
    p.scale(scale, scale)

    # --- document: hollow white outline ---------------------------------
    doc = QRectF(2.5, 2.5, 25, 20)     # .5 offsets -> crisp 1 px at 1x
    p.setBrush(Qt.NoBrush)             # interior stays transparent
    p.setPen(QPen(DOC_LINE, DOC_PEN_W, Qt.SolidLine,
                  Qt.FlatCap, Qt.RoundJoin))
    p.drawRoundedRect(doc, 3, 3)

    # --- text lines: also white strokes ---------------------------------
    p.setPen(QPen(DOC_LINE, DOC_PEN_W, Qt.SolidLine,
                  Qt.RoundCap, Qt.RoundJoin))
    p.drawLine(QPointF(6.5, 7.5),  QPointF(23.5, 7.5))
    p.drawLine(QPointF(6.5, 11.5), QPointF(16.5, 11.5))
    p.drawLine(QPointF(6.5, 15.5), QPointF(10.5, 15.5))

    # --- transparent halo so the badge detaches from the outline --------
    p.setCompositionMode(QPainter.CompositionMode_Clear)
    p.setPen(QPen(Qt.black, 2))
    p.setBrush(Qt.NoBrush)
    p.drawEllipse(QRectF(11.5, 11.5, 21, 21))
    p.setCompositionMode(QPainter.CompositionMode_SourceOver)

    # --- status badge ---------------------------------------------------
    p.setPen(Qt.NoPen)
    p.setBrush(QColor(BADGE_COLORS.get(level, BADGE_COLORS["warn"])))
    p.drawEllipse(13, 13, 18, 18)      # centre (22, 22), r = 9

    # --- glyph (centred on 22, 22) --------------------------------------
    p.setPen(QPen(QColor("#ffffff"), 2, Qt.SolidLine,
                  Qt.RoundCap, Qt.RoundJoin))
    if level == "ok":
        p.drawLine(QPointF(18.5, 22.5), QPointF(21.0, 25.0))
        p.drawLine(QPointF(21.0, 25.0), QPointF(26.0, 19.0))
    elif level == "error":
        p.drawLine(QPointF(19.0, 19.0), QPointF(25.0, 25.0))
        p.drawLine(QPointF(25.0, 19.0), QPointF(19.0, 25.0))
    else:
        p.drawLine(QPointF(19.0, 22.0), QPointF(25.0, 22.0))

    p.end()
    return pix


def make_icon(level):
    icon = QIcon()
    for scale in (1, 2, 3):
        icon.addPixmap(_render_icon(level, scale))
    return icon


def read_status():
    result = {}
    for name in NAMES:
        try:
            with open(
                os.path.join(STATUS_DIR, name + ".json"), encoding="utf-8"
            ) as handle:
                result[name] = json.load(handle)
        except (OSError, ValueError):
            result[name] = None
    return result


def short_date(value):
    if not value:
        return "never"
    try:
        return datetime.fromisoformat(value).strftime("%b %d")
    except ValueError:
        return str(value)


def full_date(value):
    if not value:
        return "never"
    try:
        return datetime.fromisoformat(value).strftime("%d %b %H:%M")
    except ValueError:
        return str(value)


def summarize(data):
    worst = "ok"
    newest = None
    for name in NAMES:
        item = data.get(name)
        if not item:
            continue
        run = item.get("last_run")
        if run and (newest is None or run > newest):
            newest = run
        status = item.get("status")
        if status == "error":
            worst = "error"
        elif status != "ok" and worst == "ok":
            worst = "warn"
    return worst, newest


class Popup(QWidget):
    def __init__(self, app, controller):
        super().__init__()
        self.controller = controller
        flags = {
            "bypass": Qt.Popup | Qt.FramelessWindowHint | Qt.BypassWindowManagerHint,
            "splash": Qt.SplashScreen | Qt.FramelessWindowHint,
            "tool": Qt.Tool | Qt.FramelessWindowHint,
            "popup": Qt.Popup | Qt.FramelessWindowHint,
        }.get(MODE, Qt.Popup | Qt.FramelessWindowHint | Qt.BypassWindowManagerHint)
        self.setWindowFlags(flags)
        self.setWindowRole("quake")
        with open("/tmp/opencode/tray-popup.log", "a", encoding="utf-8") as log:
            log.write(
                f"{datetime.now().isoformat()} mode={MODE} flags={int(self.windowFlags())} "
                f"role={self.windowRole()} app={QApplication.applicationName()} "
                f"desktop={QApplication.desktopFileName()} platform={QApplication.platformName()}\n"
            )
        self.setStyleSheet("""
            QWidget { background: #252525; color: #ececec; }
            QLabel { padding: 2px 6px; }
            QPushButton { background: transparent; border: 0; text-align: left;
                          padding: 6px 8px; color: #ececec; }
            QPushButton:hover { background: #3a3a3a; }
            QToolButton { background: transparent; border: 0; padding: 2px; }
            QToolButton:hover { background: #3a3a3a; }
        """)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(2)

        title = QLabel("Backups")
        title.setStyleSheet(
            "font-weight: bold; font-size: 12px; padding: 2px 6px 6px 6px;"
        )
        layout.addWidget(title)

        data = read_status()
        icon = QApplication.style().standardIcon(QStyle.SP_BrowserReload)
        for name in NAMES:
            item = data.get(name)
            status = item.get("status", "never") if item else "never"
            run = full_date(item.get("last_run")) if item else "never"
            row = QFrame()
            row_layout = QHBoxLayout(row)
            row_layout.setContentsMargins(4, 2, 4, 2)
            row_layout.addWidget(QLabel(f"{name}: {status}, {run}"), 1)
            button = QToolButton()
            button.setIcon(icon)
            button.setToolTip(f"Back up {name} now")
            button.clicked.connect(lambda checked=False, n=name: self.run_backup(n))
            row_layout.addWidget(button)
            layout.addWidget(row)

        line = QFrame()
        line.setFrameShape(QFrame.HLine)
        layout.addWidget(line)

        for text, action in (
            ("Update system and server (update -s)", self.controller.run_update),
            ("Unlock codes", self.controller.run_key_open),
            ("Seal codes", self.controller.run_key_seal),
            ("Open staging folder", self.controller.open_folder),
            ("Quit", self.controller.app.quit),
        ):
            button = QPushButton(text)
            button.clicked.connect(
                lambda checked=False, fn=action: (fn(), self.close())
            )
            layout.addWidget(button)

        hint = QLabel(
            f"backup: {BUNDLE}\nunlocks to: {UNLOCK_DIR}\n"
            "wrapped key: beside unlocked Codes\n"
            f"mode: {MODE}"
        )
        hint.setStyleSheet("color: #a9a9a9; font-size: 10px; padding: 6px 8px 2px 8px;")
        layout.addWidget(hint)

        self.move(QCursor.pos())

    def run_backup(self, name):
        self.controller.run_backup(name)
        self.close()


def read_log(name):
    path = os.path.join(STATUS_DIR, name + ".log")
    try:
        with open(path, encoding="utf-8", errors="replace") as handle:
            text = handle.read()
        return text[-100_000:] if len(text) > 100_000 else text
    except OSError as error:
        return f"No log available: {error}\nExpected at {path}\n"


class LogWindow(QDialog):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Backup logs")
        self.resize(900, 600)
        layout = QVBoxLayout(self)
        self.tabs = QTabWidget()
        for name in NAMES:
            view = QPlainTextEdit()
            view.setReadOnly(True)
            view.setLineWrapMode(QPlainTextEdit.NoWrap)
            view.setPlainText(read_log(name))
            view.setStyleSheet("font-family: monospace; font-size: 11px;")
            self.tabs.addTab(view, name)
        layout.addWidget(self.tabs)
        buttons = QDialogButtonBox(QDialogButtonBox.Close)
        buttons.rejected.connect(self.close)
        layout.addWidget(buttons)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.refresh)
        self.timer.start(3000)

    def refresh(self):
        for index, name in enumerate(NAMES):
            view = self.tabs.widget(index)
            text = read_log(name)
            if view.toPlainText() != text:
                scroll = view.verticalScrollBar()
                at_bottom = scroll.value() >= scroll.maximum() - 5
                view.setPlainText(text)
                if at_bottom:
                    scroll.setValue(scroll.maximum())


def load_flash_config():
    try:
        with open(FLASH_CONFIG, encoding="utf-8") as handle:
            data = json.load(handle)
        if isinstance(data, dict) and isinstance(data.get("drives"), dict):
            return data
    except (OSError, ValueError):
        pass
    return {"drives": {}}


def save_flash_config(data):
    os.makedirs(os.path.dirname(FLASH_CONFIG), exist_ok=True)
    with open(FLASH_CONFIG, "w", encoding="utf-8") as handle:
        json.dump(data, handle, indent=2)


def list_flash_drives():
    """Mounted USB block devices, identified by a stable UUID or label and size."""
    result = subprocess.run(
        ["lsblk", "-J", "-o", "NAME,TRAN,TYPE,SIZE,MOUNTPOINT,LABEL,UUID"],
        capture_output=True, text=True, check=False,
    )
    if result.returncode != 0:
        return []
    try:
        devices = json.loads(result.stdout).get("blockdevices", [])
    except ValueError:
        return []
    found = []

    def walk(devices_list, parent_usb=False):
        for dev in devices_list:
            usb = parent_usb or dev.get("tran") == "usb"
            mount = dev.get("mountpoint")
            if mount and usb:
                key = dev.get("uuid") or f"{(dev.get('label') or dev.get('name') or '')}:{dev.get('size')}"
                found.append({
                    "key": key,
                    "name": dev.get("name") or "",
                    "label": dev.get("label") or "",
                    "size": dev.get("size") or "",
                    "mount": mount,
                })
            walk(dev.get("children", []) or [], usb)

    walk(devices)
    return found


class FlashDriveDialog(QDialog):
    """Select a mounted drive and manage its saved directory and marked state."""

    def __init__(self, controller):
        super().__init__()
        self.controller = controller
        self.setWindowTitle("Copy Backups to a flash drive")
        self.resize(620, 360)
        layout = QVBoxLayout(self)
        self.list = QListWidget()
        self.list.currentItemChanged.connect(self.on_select)
        layout.addWidget(self.list)
        self.info = QLabel("Select a mounted flash drive")
        self.info.setWordWrap(True)
        layout.addWidget(self.info)
        buttons = QHBoxLayout()
        self.copy_button = QPushButton("Copy now")
        self.directory_button = QPushButton("Change directory")
        self.mark_button = QPushButton("Mark as backup drive")
        self.close_button = QPushButton("Close")
        self.copy_button.clicked.connect(self.copy_now)
        self.directory_button.clicked.connect(self.change_directory)
        self.mark_button.clicked.connect(self.toggle_mark)
        self.close_button.clicked.connect(self.close)
        for button in (self.copy_button, self.directory_button, self.mark_button, self.close_button):
            buttons.addWidget(button)
        layout.addLayout(buttons)
        self.drives = []
        self.copy_process = None
        self.progress_timer = None
        self.refresh()

    def refresh(self):
        previous = self.selected_drive() if self.list.count() else None
        previous_key = previous["key"] if previous else None
        self.drives = list_flash_drives()
        config = load_flash_config()
        self.list.clear()
        for drive in self.drives:
            saved = config["drives"].get(drive["key"], {})
            directory = saved.get("directory", "")
            mark = "MARKED" if saved.get("marked") else ""
            text = f"{drive['label'] or drive['name']} - {drive['size']} - {drive['mount']}"
            if directory:
                text += f" - {directory}"
            if mark:
                text += f" [{mark}]"
            item = QListWidgetItem(text)
            item.setData(Qt.UserRole, drive)
            self.list.addItem(item)
            if drive["key"] == previous_key:
                self.list.setCurrentItem(item)
        if not self.drives:
            self.info.setText("No mounted USB drives found. Insert a flash drive and try again.")
        self.on_select()

    def selected_drive(self):
        item = self.list.currentItem()
        return item.data(Qt.UserRole) if item else None

    def on_select(self):
        drive = self.selected_drive()
        enabled = drive is not None
        self.copy_button.setEnabled(enabled)
        self.directory_button.setEnabled(enabled)
        self.mark_button.setEnabled(enabled)
        if not drive:
            self.info.setText("Select a mounted flash drive")
            return
        saved = load_flash_config()["drives"].get(drive["key"], {})
        directory = saved.get("directory") or "drive root"
        marked = "yes" if saved.get("marked") else "no"
        self.info.setText(
            f"Destination: {drive['mount']}/{saved.get('directory', '')}/Backups\n"
            f"Directory: {directory}\nMarked for automatic copy: {marked}"
        )
        self.mark_button.setText("Unmark backup drive" if saved.get("marked") else "Mark as backup drive")

    def copy_now(self):
        drive = self.selected_drive()
        if not drive:
            return
        for button in (self.copy_button, self.directory_button, self.mark_button):
            button.setEnabled(False)
        self.copy_process = self.controller.copy_to_drive(drive)
        self.info.setText(f"Copying Backups to {drive['label'] or drive['name']}...")
        self.progress_timer = QTimer(self)
        self.progress_timer.timeout.connect(self.update_progress)
        self.progress_timer.start(500)
        if self.copy_process is not None:
            self.copy_process.finished.connect(self.copy_finished)

    def update_progress(self):
        path = "/hdd/backup-staging/flash-copy.log"
        try:
            with open(path, encoding="utf-8", errors="replace") as handle:
                handle.seek(max(0, os.path.getsize(path) - 4000))
                tail = handle.read()
        except OSError:
            return
        parts = [part.strip() for part in tail.replace("\r", "\n").split("\n") if part.strip()]
        line = parts[-1] if parts else ""
        percent = ""
        for token in line.split():
            if token.endswith("%"):
                percent = token
                break
        drive = self.selected_drive()
        label = drive["label"] or drive["name"] if drive else "drive"
        self.info.setText(
            f"Copying Backups to {label}... {percent}\n"
            "The window will close when the copy finishes."
        )

    def copy_finished(self, code, status):
        if self.progress_timer:
            self.progress_timer.stop()
            self.progress_timer = None
        if code == 0:
            self.info.setText("Copy complete. Closing...")
            QTimer.singleShot(1500, self.close)
        else:
            self.info.setText("Copy failed. See /hdd/backup-staging/flash-copy.log")
            for button in (self.copy_button, self.directory_button, self.mark_button):
                button.setEnabled(True)

    def change_directory(self):
        drive = self.selected_drive()
        if not drive:
            return
        relative, ok = QInputDialog.getText(
            self, "Directory on the drive",
            "Directory relative to the drive root (blank for root):",
            text=load_flash_config()["drives"].get(drive["key"], {}).get("directory", ""),
        )
        if not ok:
            return
        relative = relative.strip().strip("/")
        if relative.startswith("..") or os.path.isabs(relative):
            self.info.setText("Directory must be inside the drive, relative to its root")
            return
        if not os.path.isdir(os.path.join(drive["mount"], relative)):
            self.info.setText("That directory does not exist on the drive")
            return
        config = load_flash_config()
        entry = config["drives"].setdefault(drive["key"], {})
        entry["directory"] = relative
        entry["label"] = drive["label"]
        save_flash_config(config)
        self.refresh()

    def toggle_mark(self):
        drive = self.selected_drive()
        if not drive:
            return
        config = load_flash_config()
        entry = config["drives"].setdefault(drive["key"], {})
        entry["marked"] = not entry.get("marked", False)
        entry["label"] = drive["label"]
        save_flash_config(config)
        self.controller.remember_flash_drives()
        self.refresh()


def standard_icon(name):
    return QApplication.style().standardIcon(name)


def make_menu(controller):
    """One styled menu used for right-click; left-click does nothing."""
    menu = QMenu()
    menu.setStyleSheet("""
        QMenu { background: #252525; color: #ededed; padding: 6px 3px;
                border: 1px solid #3a3a3a; }
        QMenu::item { padding: 7px 26px 7px 30px; margin: 1px 4px;
                      border-radius: 4px; }
        QMenu::item:selected { background: #3d6a8f; }
        QMenu::separator { height: 1px; background: #3a3a3a;
                           margin: 5px 12px; }
        QMenu::icon { padding-left: 8px; }
    """)

    data = read_status()
    worst, newest = summarize(data)
    status_icon = standard_icon(
        QStyle.SP_DialogApplyButton if worst == "ok" else QStyle.SP_MessageBoxWarning
    )
    not_run = sum(1 for name in NAMES if not data.get(name))
    label = f"Backups: {worst} - {short_date(newest)}"
    if not_run:
        label += f" ({not_run} not run)"
    if newest:
        try:
            label = label.replace(short_date(newest), datetime.fromisoformat(newest).strftime("%d %b"))
        except ValueError:
            pass
    header = QAction(status_icon, label, menu)
    header.setToolTip("Open the latest logs for each backup")
    header.triggered.connect(controller.show_logs)
    menu.addAction(header)

    reload_icon = standard_icon(QStyle.SP_BrowserReload)
    for name in NAMES:
        item = data.get(name)
        state = item.get("status", "never") if item else "never"
        run = full_date(item.get("last_run")) if item else "never"
        action = QAction(reload_icon, f"{name}: {state} - {run}", menu)
        action.triggered.connect(lambda checked=False, n=name: controller.run_backup(n))
        menu.addAction(action)

    menu.addSeparator()
    for text, icon_name, fn in (
        ("Unlock codes", QStyle.SP_DialogOpenButton, controller.run_key_open),
        ("Seal codes", QStyle.SP_DialogSaveButton, controller.run_key_seal),
    ):
        action = QAction(standard_icon(icon_name), text, menu)
        action.triggered.connect(fn)
        menu.addAction(action)

    menu.addSeparator()
    for text, icon_name, fn in (
        ("Open staging directory", QStyle.SP_DirOpenIcon, controller.open_folder),
        ("Copy Backups to flash drive", QStyle.SP_DriveHDIcon, controller.show_flash_dialog),
        ("Update system and server", QStyle.SP_ArrowUp, controller.run_update),
        ("Quit", QStyle.SP_DialogCloseButton, controller.app.quit),
    ):
        action = QAction(standard_icon(icon_name), text, menu)
        action.triggered.connect(fn)
        menu.addAction(action)
    return menu


class Tray(QObject):
    def __init__(self, app):
        super().__init__()
        self.app = app
        self.last_errors = {}
        self.popup = None
        self.log_window = None
        self.flash_dialog = None
        self.seen_drives = set()
        self.icon = QSystemTrayIcon(make_icon("warn"), app)
        self.icon.activated.connect(self.on_activate)
        self.menu = make_menu(self)
        self.menu.aboutToShow.connect(self.rebuild_menu)
        self.icon.setContextMenu(self.menu)
        self.icon.show()
        self.timer = QTimer(app)
        self.timer.timeout.connect(self.refresh)
        self.timer.start(60_000)
        self.flash_timer = QTimer(app)
        self.flash_timer.timeout.connect(self.check_flash_drives)
        self.flash_timer.start(15_000)
        self.remember_flash_drives()
        self.refresh()

    def refresh(self):
        data = read_status()
        worst, newest = summarize(data)
        self.icon.setIcon(make_icon(worst))
        self.icon.setToolTip(short_date(newest))
        for name in NAMES:
            item = data.get(name)
            if not item or item.get("status") != "error":
                self.last_errors[name] = None
                continue
            run = item.get("last_run")
            if self.last_errors.get(name) != run:
                self.icon.showMessage(
                    f"Backup {name} failed",
                    item.get("message", ""),
                    QSystemTrayIcon.Critical,
                    8000,
                )
            self.last_errors[name] = run

    def on_activate(self, reason):
        with open("/tmp/opencode/tray-click.log", "a", encoding="utf-8") as log:
            log.write(
                f"{datetime.now().isoformat()} activation {reason} (left-click ignored)\n"
            )

    def log_geometry(self, position):
        with open("/tmp/opencode/tray-popup.log", "a", encoding="utf-8") as log:
            log.write(
                f"{datetime.now().isoformat()} cursor=({position.x()},{position.y()}) "
                f"window=({self.popup.x()},{self.popup.y()}) "
                f"frame=({self.popup.frameGeometry().x()},{self.popup.frameGeometry().y()})\n"
            )

    def run_backup(self, name):
        subprocess.Popen([RUNNER, name, SCRIPTS[name]])

    def run_update(self):
        env = os.environ.copy()
        env.pop("TMUX", None)
        subprocess.Popen(
            [
                "alacritty",
                "-e",
                "zsh",
                "-c",
                "source /home/rad1an/dotfiles/config/zsh/aliases.zsh; update -s",
            ],
            env=env,
        )

    def run_key_open(self):
        subprocess.Popen(
            [
                "/usr/bin/python3",
                "/home/rad1an/dotfiles/scripts/backup-key.py",
                "open",
            ]
        )

    def run_key_seal(self):
        subprocess.Popen(
            [
                "/usr/bin/python3",
                "/home/rad1an/dotfiles/scripts/backup-key.py",
                "seal",
            ]
        )

    def open_folder(self):
        subprocess.Popen(["xdg-open", "/hdd/drive/Backups/staged"])

    def remember_flash_drives(self):
        self.seen_drives = {drive["key"] for drive in list_flash_drives()}

    def check_flash_drives(self):
        current = list_flash_drives()
        current_keys = {drive["key"] for drive in current}
        config = load_flash_config()
        for drive in current:
            if drive["key"] in self.seen_drives:
                continue
            entry = config["drives"].get(drive["key"], {})
            if entry.get("marked"):
                self.copy_to_drive(drive, automatic=True)
        self.seen_drives = current_keys

    def show_flash_dialog(self):
        if self.flash_dialog is None or not self.flash_dialog.isVisible():
            self.flash_dialog = FlashDriveDialog(self)
            self.flash_dialog.show()
        else:
            self.flash_dialog.raise_()
            self.flash_dialog.activateWindow()

    def copy_to_drive(self, drive, automatic=False):
        config = load_flash_config()
        entry = config["drives"].get(drive["key"], {})
        directory = entry.get("directory", "")
        process = QProcess(self)
        process.start(FLASH_SCRIPT, [drive["mount"], directory])
        label = drive["label"] or drive["name"]

        def finished(code, status):
            if code == 0:
                message = f"Backups copied to {label}"
                icon = QSystemTrayIcon.Information
            else:
                message = f"Flash drive copy failed for {label}. See flash-copy.log"
                icon = QSystemTrayIcon.Critical
            self.icon.showMessage("Flash drive backup", message, icon, 8000)

        process.finished.connect(finished)
        if automatic:
            self.icon.showMessage(
                "Flash drive backup", f"Marked drive {label} inserted - copying Backups",
                QSystemTrayIcon.Information, 5000,
            )
        return process

    def rebuild_menu(self):
        menu = make_menu(self)
        menu.aboutToShow.connect(self.rebuild_menu)
        self.menu = menu
        self.icon.setContextMenu(menu)

    def show_logs(self):
        if self.log_window is None or not self.log_window.isVisible():
            self.log_window = LogWindow()
            self.log_window.show()
        else:
            self.log_window.raise_()
            self.log_window.activateWindow()


if __name__ == "__main__":
    application = QApplication(sys.argv)
    application.setQuitOnLastWindowClosed(False)
    tray = Tray(application)
    sys.exit(application.exec_())

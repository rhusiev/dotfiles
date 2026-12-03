"""Copy /hdd/drive/Backups to USB flash drives, by hand or when a marked one appears."""

from __future__ import annotations

import json
import os
import subprocess
from collections.abc import Callable
from pathlib import Path

from PyQt6.QtCore import QObject, QProcess, Qt, QTimer
from PyQt6.QtWidgets import (
    QCheckBox, QDialog, QHBoxLayout, QInputDialog, QLabel, QPushButton,
    QTreeWidget, QTreeWidgetItem, QVBoxLayout,
)

FLASH_SCRIPT = Path(__file__).resolve().parent / "to-flash.sh"
FLASH_LOG = Path("/hdd/backup-staging/flash-copy.log")
CONFIG_PATH = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "backup" / "flash-drives.json"
PROGRESS_INTERVAL_MS = 500
LOG_TAIL_BYTES = 4000
CLOSE_DELAY_MS = 1500
DIALOG_SIZE = (620, 380)

Notify = Callable[[str, str, bool], None]


def load_config() -> dict:
    try:
        config = json.loads(CONFIG_PATH.read_text())
    except (OSError, ValueError):
        return {"drives": {}}
    if not isinstance(config.get("drives"), dict):
        return {"drives": {}}
    return config


def save_config(config: dict) -> None:
    CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
    CONFIG_PATH.write_text(json.dumps(config, indent=2) + "\n")


def _walk(nodes: list[dict], parent_usb: bool, found: list[dict]) -> None:
    for node in nodes:
        is_usb = parent_usb or node.get("tran") == "usb"
        if is_usb and node.get("mountpoint"):
            label = node.get("label") or node.get("name") or ""
            found.append({
                "key": node.get("uuid") or f"{label}:{node.get('size')}",
                "label": label,
                "size": node.get("size") or "",
                "mount": node["mountpoint"],
            })
        _walk(node.get("children", []), is_usb, found)


def list_drives() -> list[dict]:
    """Mounted partitions on USB devices, from lsblk."""
    result = subprocess.run(
        ["lsblk", "-J", "-o", "NAME,TRAN,TYPE,SIZE,MOUNTPOINT,LABEL,UUID"],
        capture_output=True, text=True, check=False,
    )
    try:
        devices = json.loads(result.stdout).get("blockdevices", []) if result.returncode == 0 else []
    except ValueError:
        return []
    found: list[dict] = []
    _walk(devices, False, found)
    return found


class Copier(QObject):
    """Runs to-flash.sh, one copy per drive at a time, and reports each result once."""

    def __init__(self, notify: Notify) -> None:
        super().__init__()
        self.notify = notify
        self.running: dict[str, QProcess] = {}
        self.seen: set[str] = set()

    def start(self, drive: dict, on_done: Callable[[bool], None] | None = None) -> QProcess | None:
        """Start a copy. on_done replaces the notification, for the dialog."""
        if drive["key"] in self.running:
            return None
        directory = load_config()["drives"].get(drive["key"], {}).get("directory", "")
        process = QProcess(self)
        self.running[drive["key"]] = process

        def finished(succeeded: bool) -> None:
            if self.running.pop(drive["key"], None) is None:
                return
            if on_done is not None and on_done(succeeded):
                return
            self.notify("Flash drive", f"Backups copied to {drive['label']}" if succeeded
                        else f"Copy to {drive['label']} failed. See {FLASH_LOG}", not succeeded)

        process.finished.connect(lambda code, _status: finished(code == 0))
        process.errorOccurred.connect(
            lambda error: finished(False) if error == QProcess.ProcessError.FailedToStart else None)
        process.start(str(FLASH_SCRIPT), [drive["mount"], directory])
        return process

    def poll(self) -> None:
        """Copy each marked drive that appeared since the last poll, at start too."""
        drives = list_drives()
        marked = load_config()["drives"]
        for drive in drives:
            if drive["key"] not in self.seen and marked.get(drive["key"], {}).get("marked"):
                self.notify("Flash drive", f"{drive['label']} inserted, copying Backups", False)
                self.start(drive)
        self.seen = {drive["key"] for drive in drives}


def copy_progress() -> str:
    """The last percentage rsync wrote to the copy log."""
    try:
        with FLASH_LOG.open("rb") as log:
            log.seek(max(0, log.seek(0, os.SEEK_END) - LOG_TAIL_BYTES))
            tail = log.read().decode(errors="replace")
    except OSError:
        return ""
    parts = [part for part in tail.replace("\r", "\n").split("\n") if part.strip()]
    return next((token for token in parts[-1].split() if token.endswith("%")), "") if parts else ""


class FlashDialog(QDialog):
    """Pick a mounted drive, its folder and automatic copy, then copy."""

    def __init__(self, copier: Copier) -> None:
        super().__init__()
        self.copier = copier
        self.setWindowTitle("Copy Backups to a flash drive")
        self.resize(*DIALOG_SIZE)
        self.tree = QTreeWidget()
        self.tree.setHeaderLabels(["Drive", "Size", "Folder"])
        self.tree.setRootIsDecorated(False)
        self.tree.currentItemChanged.connect(self._select)
        self.info = QLabel()
        self.info.setWordWrap(True)
        self.info.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.automatic = QCheckBox("Copy automatically when inserted")
        self.automatic.toggled.connect(self._set_automatic)
        self.folder_button = QPushButton("Change folder…")
        self.folder_button.clicked.connect(self._change_folder)
        self.copy_button = QPushButton("Copy now")
        self.copy_button.setDefault(True)
        self.copy_button.clicked.connect(self._copy)
        close = QPushButton("Close")
        close.clicked.connect(self.close)
        buttons = QHBoxLayout()
        buttons.addWidget(self.folder_button)
        buttons.addStretch()
        buttons.addWidget(close)
        buttons.addWidget(self.copy_button)
        layout = QVBoxLayout(self)
        for widget in (self.tree, self.info, self.automatic):
            layout.addWidget(widget)
        layout.addLayout(buttons)
        self.progress = QTimer(self)
        self.progress.timeout.connect(self._show_progress)
        self.copying: dict | None = None
        self.refresh()

    def refresh(self) -> None:
        previous = self._drive()
        self.tree.clear()
        saved = load_config()["drives"]
        for drive in list_drives():
            folder = saved.get(drive["key"], {}).get("directory") or "drive root"
            item = QTreeWidgetItem([drive["label"], drive["size"], folder])
            item.setData(0, Qt.ItemDataRole.UserRole, drive)
            self.tree.addTopLevelItem(item)
            if previous and drive["key"] == previous["key"] or self.tree.currentItem() is None:
                self.tree.setCurrentItem(item)
        for column in range(self.tree.columnCount()):
            self.tree.resizeColumnToContents(column)
        self._select()

    def _drive(self) -> dict | None:
        item = self.tree.currentItem()
        return item.data(0, Qt.ItemDataRole.UserRole) if item else None

    def _select(self) -> None:
        drive = self._drive()
        idle = self.copying is None
        for widget in (self.copy_button, self.folder_button, self.automatic):
            widget.setEnabled(drive is not None and idle)
        if not idle:
            return
        if drive is None:
            self.info.setText("No mounted USB drive. Insert one and reopen this window.")
            return
        entry = load_config()["drives"].get(drive["key"], {})
        destination = Path(drive["mount"], entry.get("directory", ""), "Backups")
        self.info.setText(f"Copies /hdd/drive/Backups to {destination}, deleting files there that the source lacks")
        self.automatic.blockSignals(True)
        self.automatic.setChecked(bool(entry.get("marked")))
        self.automatic.blockSignals(False)

    def _update_entry(self, drive: dict, **values: object) -> None:
        config = load_config()
        entry = config["drives"].setdefault(drive["key"], {})
        entry.update(label=drive["label"], **values)
        save_config(config)

    def _set_automatic(self, marked: bool) -> None:
        drive = self._drive()
        if drive is not None:
            self._update_entry(drive, marked=marked)
            # Marking an inserted drive must not start a copy on the next poll
            self.copier.seen.add(drive["key"])

    def _change_folder(self) -> None:
        drive = self._drive()
        if drive is None:
            return
        current = load_config()["drives"].get(drive["key"], {}).get("directory", "")
        text, accepted = QInputDialog.getText(
            self, "Folder on the drive", "Folder relative to the drive root, blank for the root:", text=current)
        if not accepted:
            return
        relative = text.strip().strip("/")
        if relative.startswith(".."):
            self.info.setText("The folder must be inside the drive")
        elif not Path(drive["mount"], relative).is_dir():
            self.info.setText(f"{relative} does not exist on the drive")
        else:
            self._update_entry(drive, directory=relative)
            self.refresh()

    def _copy(self) -> None:
        drive = self._drive()
        if drive is None:
            return
        if self.copier.start(drive, self._copied) is None:
            self.info.setText(f"A copy to {drive['label']} is already running")
            return
        self.copying = drive
        self._select()
        self.info.setText(f"Copying to {drive['label']}…")
        self.progress.start(PROGRESS_INTERVAL_MS)

    def _show_progress(self) -> None:
        if self.copying is not None:
            percent = copy_progress()
            self.info.setText(f"Copying to {self.copying['label']}… {percent}".rstrip())

    def _copied(self, succeeded: bool) -> bool:
        """Show the result here. Returns False when closed, so the tray notifies."""
        self.progress.stop()
        self.copying = None
        if not self.isVisible():
            return False
        self._select()
        if succeeded:
            self.info.setText("Copied. Closing…")
            QTimer.singleShot(CLOSE_DELAY_MS, self.close)
        else:
            self.info.setText(f"Copy failed. See {FLASH_LOG}")
        return True

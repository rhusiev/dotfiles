"""Tray icons, the status window and the key and session dialogs."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from PyQt6.QtCore import QPointF, QProcess, QRectF, Qt, pyqtSignal
from PyQt6.QtGui import QColor, QFontDatabase, QIcon, QPainter, QPen, QPixmap
from PyQt6.QtWidgets import (
    QDialog, QDialogButtonBox, QHBoxLayout, QHeaderView, QLabel, QPlainTextEdit, QPushButton,
    QTabWidget, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget,
)

from tray_jobs import Job, State, ago, exact, read_log

COLORS = {
    State.OK: "#2e9e5b",
    State.FAILED: "#d23f3f",
    State.NEVER: "#d9861c",
    State.RUNNING: "#3b7dd8",
}
MARKS = {State.OK: "✓", State.FAILED: "✕", State.NEVER: "–", State.RUNNING: "↻"}
WHITE = QColor("#ffffff")
ICON_SIZE = 32
ICON_SCALES = (1, 2, 3)
BADGE_SIZES = (16, 32, 48)
GLYPH_PEN_RATIO = 0.22
MARK_PEN_RATIO = 0.09
ARC_START_DEG = 90
ARC_SPAN_DEG = 270
QT_DEGREE_STEPS = 16
SCROLL_BOTTOM_SLACK_PX = 5
WINDOW_SIZE = (860, 560)
DIALOG_WIDTH = 560
KEY_STORE = Path("/hdd/drive/Backups/keys")
KEY_USES = {
    "grassmaps-release": "Grass Maps app release",
    "commuterlviv-release": "CommuterLviv app release",
}
DOCUMENT_KEY_PREFIX = "pb_"


def _paint_glyph(painter: QPainter, state: State, center: QPointF, radius: float,
                color: QColor = WHITE, pen_ratio: float = GLYPH_PEN_RATIO) -> None:
    pen = QPen(color, radius * pen_ratio * 2)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    painter.setPen(pen)
    painter.setBrush(Qt.BrushStyle.NoBrush)
    x, y, r = center.x(), center.y(), radius
    if state is State.OK:
        painter.drawPolyline([QPointF(x - 0.45 * r, y + 0.05 * r), QPointF(x - 0.1 * r, y + 0.4 * r),
                              QPointF(x + 0.5 * r, y - 0.35 * r)])
    elif state is State.FAILED:
        painter.drawLine(QPointF(x - 0.35 * r, y - 0.35 * r), QPointF(x + 0.35 * r, y + 0.35 * r))
        painter.drawLine(QPointF(x + 0.35 * r, y - 0.35 * r), QPointF(x - 0.35 * r, y + 0.35 * r))
    elif state is State.NEVER:
        painter.drawLine(QPointF(x - 0.4 * r, y), QPointF(x + 0.4 * r, y))
    else:
        arc = QRectF(x - 0.45 * r, y - 0.45 * r, 0.9 * r, 0.9 * r)
        painter.drawArc(arc, ARC_START_DEG * QT_DEGREE_STEPS, ARC_SPAN_DEG * QT_DEGREE_STEPS)
        painter.drawPolyline([QPointF(x - 0.05 * r, y - 0.7 * r), QPointF(x + 0.15 * r, y - 0.45 * r),
                              QPointF(x - 0.1 * r, y - 0.25 * r)])


def _paint_badge(painter: QPainter, state: State, rect: QRectF) -> None:
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor(COLORS[state]))
    painter.drawEllipse(rect)
    _paint_glyph(painter, state, rect.center(), rect.width() / 2)


def _pixmap(size: int, scale: int) -> tuple[QPixmap, QPainter]:
    pixmap = QPixmap(size * scale, size * scale)
    pixmap.setDevicePixelRatio(scale)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    return pixmap, painter


def badge_icon(state: State) -> QIcon:
    """A thin colored mark, without a disc, for menu rows and tabs."""
    icon = QIcon()
    for size in BADGE_SIZES:
        pixmap, painter = _pixmap(size, 1)
        _paint_glyph(painter, state, QPointF(size / 2, size / 2), size / 2,
                     QColor(COLORS[state]), MARK_PEN_RATIO)
        painter.end()
        icon.addPixmap(pixmap)
    return icon


def tray_icon(state: State) -> QIcon:
    """A document outline with the worst state as a badge."""
    icon = QIcon()
    for scale in ICON_SCALES:
        pixmap, painter = _pixmap(ICON_SIZE, scale)
        pen = QPen(WHITE, 1.0)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        painter.setPen(pen)
        painter.drawRoundedRect(QRectF(2.5, 2.5, 25, 20), 3, 3)
        for y, end in ((7.5, 23.5), (11.5, 16.5), (15.5, 10.5)):
            painter.drawLine(QPointF(6.5, y), QPointF(end, y))
        # Clear a halo so the badge reads against the outline
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Clear)
        painter.setPen(QPen(Qt.GlobalColor.black, 2))
        painter.drawEllipse(QRectF(11.5, 11.5, 21, 21))
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)
        _paint_badge(painter, state, QRectF(13, 13, 18, 18))
        painter.end()
        icon.addPixmap(pixmap)
    return icon


def _pill_style(state: State) -> str:
    color = COLORS[state]
    return (f"color: {color}; border: 1px solid {color}; border-radius: 9px;"
            "padding: 1px 8px; font-weight: 600;")


class JobPane(QWidget):
    """One job: its state, run times, Run now and the log of the last run."""

    run_requested = pyqtSignal(str)

    def __init__(self, job: Job) -> None:
        super().__init__()
        self.job = job
        self.pill = QLabel()
        self.last = QLabel()
        self.next = QLabel()
        self.run_button = QPushButton("Run now")
        self.run_button.clicked.connect(lambda: self.run_requested.emit(self.job.key))
        self.log = QPlainTextEdit(readOnly=True)
        self.log.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self.log.setFont(QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont))
        self.log.setPlaceholderText("No log yet. Run now makes the first one.")
        header = QHBoxLayout()
        for widget in (self.pill, self.last):
            header.addWidget(widget)
        header.addStretch()
        header.addWidget(self.next)
        header.addWidget(self.run_button)
        layout = QVBoxLayout(self)
        layout.addLayout(header)
        layout.addWidget(self.log)

    def show_job(self, job: Job) -> None:
        self.job = job
        running = job.state is State.RUNNING
        self.pill.setText(f"{MARKS[job.state]} {job.state.value}")
        self.pill.setStyleSheet(_pill_style(job.state))
        self.last.setText("Started" if running else
                          "No run recorded" if job.last_run is None else f"Last run {ago(job.last_run)}")
        self.last.setToolTip(exact(job.last_run))
        self.next.setText(f"Next run {exact(job.next_run)}" if job.next_run else "No timer")
        self.run_button.setEnabled(not running)
        self.run_button.setText("Running…" if running else "Run now")
        self.run_button.setToolTip("Already running" if running else "")
        self._show_log(read_log(job))

    def _show_log(self, text: str) -> None:
        if text == self.log.toPlainText():
            return
        bar = self.log.verticalScrollBar()
        at_bottom = bar.value() >= bar.maximum() - SCROLL_BOTTOM_SLACK_PX
        self.log.setPlainText(text)
        if at_bottom:
            bar.setValue(bar.maximum())


class StatusWindow(QWidget):
    """One tab per job. Opens on a left click on the icon or on a status row."""

    run_requested = pyqtSignal(str)

    def __init__(self, jobs: list[Job]) -> None:
        super().__init__()
        self.setWindowTitle("Backups")
        self.resize(*WINDOW_SIZE)
        self.tabs = QTabWidget()
        self.panes: dict[str, JobPane] = {}
        for job in jobs:
            pane = JobPane(job)
            pane.run_requested.connect(self.run_requested)
            self.panes[job.key] = pane
            self.tabs.addTab(pane, job.label)
        QVBoxLayout(self).addWidget(self.tabs)
        self.show_jobs(jobs)

    def show_jobs(self, jobs: list[Job]) -> None:
        for index, job in enumerate(jobs):
            self.tabs.setTabIcon(index, badge_icon(job.state))
            self.panes[job.key].show_job(job)

    def open_job(self, key: str) -> None:
        self.tabs.setCurrentWidget(self.panes[key])
        self.show()
        self.raise_()
        self.activateWindow()


def _buttons(dialog: QDialog, accept_text: str) -> tuple[QDialogButtonBox, QPushButton]:
    box = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
    accept = box.addButton(accept_text, QDialogButtonBox.ButtonRole.AcceptRole)
    accept.setDefault(True)
    box.accepted.connect(dialog.accept)
    box.rejected.connect(dialog.reject)
    return box, accept


def _tree(headers: list[str]) -> QTreeWidget:
    tree = QTreeWidget()
    tree.setHeaderLabels(headers)
    tree.setRootIsDecorated(False)
    header = tree.header()
    header.setStretchLastSection(False)
    header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
    header.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
    return tree


class KeyDialog(QDialog):
    """Pick an encrypted key to open in a terminal."""

    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("Open key")
        self.setMinimumWidth(DIALOG_WIDTH)
        self.tree = _tree(["Key", "Use"])
        for path in sorted(KEY_STORE.glob("*.jks.age")):
            name = path.name.removesuffix(".jks.age")
            is_document = name.startswith(DOCUMENT_KEY_PREFIX)
            use = "Document signing" if is_document else KEY_USES.get(name, "")
            item = QTreeWidgetItem([name, use])
            item.setData(0, Qt.ItemDataRole.UserRole, path.name)
            self.tree.addTopLevelItem(item)
        self.tree.setCurrentItem(self.tree.topLevelItem(0))
        self.tree.itemDoubleClicked.connect(self.accept)
        hint = QLabel("A terminal asks for the passphrase and keeps the key in RAM until it closes.")
        hint.setWordWrap(True)
        box, accept = _buttons(self, "Open in terminal…")
        accept.setEnabled(self.tree.topLevelItemCount() > 0)
        layout = QVBoxLayout(self)
        for widget in (self.tree, hint, box):
            layout.addWidget(widget)

    def selected(self) -> str | None:
        item = self.tree.currentItem()
        return item.data(0, Qt.ItemDataRole.UserRole) if item else None


def last_line(process: QProcess, code: int) -> str:
    error = bytes(process.readAllStandardError()).decode(errors="replace").strip()
    return error.splitlines()[-1] if error else f"exit code {code}"


def watch_process(process: QProcess, on_success: Callable[[], None],
                  on_failure: Callable[[str], None]) -> None:
    """Report how a process ends. A start failure emits no `finished` signal."""
    def finished(code: int, status: QProcess.ExitStatus) -> None:
        if status == QProcess.ExitStatus.NormalExit and code == 0:
            on_success()
        else:
            on_failure(last_line(process, code))

    def error_occurred(error: QProcess.ProcessError) -> None:
        if error == QProcess.ProcessError.FailedToStart:
            on_failure(process.errorString())

    process.finished.connect(finished)
    process.errorOccurred.connect(error_occurred)


class SessionsDialog(QDialog):
    """Check lost Claude sessions and resume them through rc-resume.sh."""

    UUID_LENGTH = 36
    STATE_WIDTH = 11
    COLUMN_GAP = 2
    UNAVAILABLE_STATES = {
        "resumed": "Already resumed in tmux",
        "live": "Still connected to claude.ai",
    }

    def __init__(self, script: Path, on_resume: Callable[[list[str]], None]) -> None:
        super().__init__()
        self.setWindowTitle("Resume sessions")
        self.setMinimumWidth(DIALOG_WIDTH)
        self.on_resume = on_resume
        self.tree = _tree(["Title", "Last"])
        self.tree.itemChanged.connect(self._count)
        self.note = QLabel()
        self.note.setWordWrap(True)
        self.is_loading = True
        self.error = ""
        self.warnings = ""
        box, self.resume_button = _buttons(self, "Resume")
        footer = QHBoxLayout()
        footer.addWidget(self.note, stretch=1)
        footer.addWidget(box)
        layout = QVBoxLayout(self)
        layout.addWidget(self.tree)
        layout.addLayout(footer)
        self._count()
        self.process = QProcess(self)
        self.process.readyReadStandardOutput.connect(self._add_rows)
        watch_process(self.process, self._loaded, self._failed)
        self.process.start(str(script), ["list"])

    def _parse(self, line: str) -> tuple[str, str, str] | None:
        """Split "uuid  state  cwd  title" as rc-resume.sh prints it."""
        uuid = line[:self.UUID_LENGTH]
        state_start = self.UUID_LENGTH + self.COLUMN_GAP
        state = line[state_start:state_start + self.STATE_WIDTH].strip()
        rest = line[state_start + self.STATE_WIDTH + self.COLUMN_GAP:]
        title = rest.split("  ", 1)[-1].strip()
        return (uuid, state, title) if len(uuid) == self.UUID_LENGTH and title else None

    def _add_rows(self) -> None:
        while self.process.canReadLine():
            line = bytes(self.process.readLine()).decode(errors="replace").rstrip("\n")
            row = self._parse(line)
            if row is None:
                continue
            uuid, state, title = row
            item = QTreeWidgetItem([title, state])
            item.setData(0, Qt.ItemDataRole.UserRole, uuid)
            item.setToolTip(0, title)
            if state in self.UNAVAILABLE_STATES:
                item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEnabled)
                item.setToolTip(1, self.UNAVAILABLE_STATES[state])
            else:
                item.setCheckState(0, Qt.CheckState.Unchecked)
            self.tree.addTopLevelItem(item)
        self._count()

    def _loaded(self) -> None:
        self.is_loading = False
        # After a failure `last_line` already took stderr into `error`
        self.warnings = bytes(self.process.readAllStandardError()).decode(errors="replace").strip()
        self._count()

    def _failed(self, reason: str) -> None:
        self.error = f"Listing failed: {reason}"
        self._loaded()

    def _checked(self) -> list[str]:
        items = (self.tree.topLevelItem(i) for i in range(self.tree.topLevelItemCount()))
        return [item.data(0, Qt.ItemDataRole.UserRole) for item in items
                if item.checkState(0) == Qt.CheckState.Checked]

    def _count(self) -> None:
        count = len(self._checked())
        if self.error:
            text = self.error
        elif self.is_loading:
            text = f"{count} selected, loading more…" if count else "Loading sessions…"
        elif self.tree.topLevelItemCount() == 0:
            text = "No sessions found"
        else:
            text = f"{count} selected"
        if self.warnings:
            text += f"\n{self.warnings}"
        self.note.setText(text)
        self.resume_button.setEnabled(count > 0)
        self.resume_button.setToolTip("" if count else "Select at least one session")

    def accept(self) -> None:
        self.on_resume(self._checked())
        super().accept()

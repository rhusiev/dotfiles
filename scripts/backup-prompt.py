#!/usr/bin/env python3
"""Qt dialogs used by backup-key.py when it has no terminal.

Args: prompt [title] [error] [mode] [start_dir]
mode is "secret" for a hidden field, "text" for a visible field, or "dir"
for a directory picker.
"""
import sys

from PyQt6.QtWidgets import (
    QApplication,
    QFileDialog,
    QInputDialog,
    QLabel,
    QLineEdit,
    QVBoxLayout,
    QWidget,
)


def text_prompt(
    app: QApplication, prompt: str, title: str, error: str, secret: bool,
) -> int:
    _ = app
    dialog = QInputDialog(None)
    dialog.setWindowTitle(title)
    label = prompt if not error else f"{error}\n\n{prompt}"
    dialog.setLabelText(label)
    dialog.setTextEchoMode(
        QLineEdit.EchoMode.Password if secret else QLineEdit.EchoMode.Normal
    )
    dialog.setMinimumWidth(520)
    if dialog.exec() != QInputDialog.DialogCode.Accepted:
        return 1
    sys.stdout.write(dialog.textValue())
    return 0


def dir_prompt(app: QApplication, prompt: str, title: str, error: str, start: str) -> int:
    _ = app
    window = QWidget()
    window.setWindowTitle(title)
    layout = QVBoxLayout(window)
    if error:
        label = QLabel(error)
        label.setStyleSheet("color: #d94841;")
        label.setWordWrap(True)
        layout.addWidget(label)
    chosen = QFileDialog.getExistingDirectory(window, prompt, start)
    if not chosen:
        return 1
    sys.stdout.write(chosen)
    return 0


def main() -> int:
    prompt = sys.argv[1] if len(sys.argv) > 1 else "Value:"
    title = sys.argv[2] if len(sys.argv) > 2 else "Backup"
    error = sys.argv[3] if len(sys.argv) > 3 else ""
    mode = sys.argv[4] if len(sys.argv) > 4 else "secret"
    start = sys.argv[5] if len(sys.argv) > 5 else ""
    app = QApplication([])
    _ = app
    if mode == "dir":
        return dir_prompt(app, prompt, title, error, start)
    return text_prompt(app, prompt, title, error, mode == "secret")


if __name__ == "__main__":
    raise SystemExit(main())

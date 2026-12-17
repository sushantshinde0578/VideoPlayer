"""Shown when no project is open: new, open and recent projects."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QHBoxLayout, QLabel, QListWidget, QListWidgetItem, QPushButton, QVBoxLayout, QWidget,
)  # fmt: skip


class StartScreen(QWidget):
    new_requested = Signal()
    open_requested = Signal()
    recent_requested = Signal(str)

    def __init__(self) -> None:
        super().__init__()
        title = QLabel("VideoEditor")
        title.setObjectName("title")
        new = QPushButton("New project")
        new.setObjectName("primary")
        new.clicked.connect(self.new_requested)
        open_ = QPushButton("Open project…")
        open_.clicked.connect(self.open_requested)
        buttons = QHBoxLayout()
        buttons.addWidget(new)
        buttons.addWidget(open_)
        buttons.addStretch()
        self.recent_label = QLabel("Recent projects")
        self.recent_label.setObjectName("section")
        self.recent = QListWidget()
        self.recent.setAccessibleName("Recent projects")
        self.recent.itemActivated.connect(
            lambda item: self.recent_requested.emit(item.data(Qt.ItemDataRole.UserRole))
        )
        column = QWidget()
        column.setFixedWidth(520)
        inner = QVBoxLayout(column)
        inner.setSpacing(14)
        inner.addStretch(1)
        inner.addWidget(title)
        inner.addLayout(buttons)
        inner.addWidget(self.recent_label)
        inner.addWidget(self.recent, 4)
        inner.addStretch(1)
        outer = QHBoxLayout(self)
        outer.addStretch()
        outer.addWidget(column)
        outer.addStretch()

    def show_recent(self, paths: list[str]) -> None:
        self.recent.clear()
        for text in paths:
            path = Path(text)
            exists = path.is_file()
            item = QListWidgetItem(f"{path.stem}\n{path.parent if exists else 'File not found: ' + text}")
            item.setData(Qt.ItemDataRole.UserRole, text)
            if not exists:
                item.setFlags(Qt.ItemFlag.NoItemFlags)
            self.recent.addItem(item)
        self.recent_label.setVisible(bool(paths))
        self.recent.setVisible(bool(paths))

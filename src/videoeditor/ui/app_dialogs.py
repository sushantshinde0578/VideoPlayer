"""Settings, keyboard shortcut and about dialogs."""

from __future__ import annotations

import os

from PySide6.QtCore import Qt
from PySide6.QtGui import QKeySequence
from PySide6.QtWidgets import (
    QAbstractItemView, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout, QHBoxLayout,
    QLineEdit, QMessageBox, QPushButton, QSpinBox, QTableWidget, QTableWidgetItem, QVBoxLayout,
)  # fmt: skip

from .. import __version__
from ..services.settings import PREVIEW_QUALITIES, Settings
from .shortcuts import SHORTCUTS


class SettingsDialog(QDialog):
    def __init__(self, settings: Settings, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Settings")
        self.setMinimumWidth(440)
        self.settings = settings
        self.theme = QComboBox()
        self.theme.addItem("Dark", "dark")
        self.theme.addItem("Light", "light")
        self.theme.setCurrentIndex(self.theme.findData(settings.theme))
        self.quality = QComboBox()
        self.quality.addItems(list(PREVIEW_QUALITIES))
        self.quality.setCurrentText(settings.preview_quality)
        self.cache = QSpinBox(minimum=64, maximum=8192, singleStep=64, suffix=" MB", value=settings.cache_mb)
        self.autosave = QSpinBox(minimum=10, maximum=3600, suffix=" seconds", value=settings.autosave_seconds)
        self.scratch = QLineEdit(settings.scratch_folder, placeholderText="Windows temporary folder")
        browse = QPushButton("Browse…")
        browse.clicked.connect(self._browse)
        row = QHBoxLayout()
        row.addWidget(self.scratch, 1)
        row.addWidget(browse)
        form = QFormLayout()
        form.addRow("Theme", self.theme)
        form.addRow("Preview quality", self.quality)
        form.addRow("Preview memory", self.cache)
        form.addRow("Autosave every", self.autosave)
        form.addRow("Scratch folder", row)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        layout.addLayout(form)
        layout.addWidget(buttons)

    def _browse(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Scratch folder", self.scratch.text())
        if folder:
            self.scratch.setText(os.path.normpath(folder))

    def accept(self) -> None:
        folder = self.scratch.text().strip()
        if folder and not os.path.isdir(folder):
            QMessageBox.warning(self, "Scratch folder", "That folder does not exist.")
            return
        self.settings.theme = self.theme.currentData()
        self.settings.preview_quality = self.quality.currentText()
        self.settings.cache_mb = self.cache.value()
        self.settings.autosave_seconds = self.autosave.value()
        self.settings.scratch_folder = folder
        self.settings.save()
        super().accept()


class ShortcutsDialog(QDialog):
    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Keyboard shortcuts")
        self.resize(480, 620)
        self.table = QTableWidget(len(SHORTCUTS), 2)
        self.table.setHorizontalHeaderLabels(["Key", "Action"])
        self.table.verticalHeader().hide()
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setShowGrid(False)
        for row, (keys, text) in enumerate(SHORTCUTS.values()):
            shown = " or ".join(
                QKeySequence(k).toString(QKeySequence.SequenceFormat.NativeText) for k in keys
            )
            self.table.setItem(row, 0, QTableWidgetItem(shown))
            self.table.setItem(row, 1, QTableWidgetItem(text))
        self.table.setColumnWidth(0, 190)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        layout.addWidget(self.table)
        layout.addWidget(buttons)


def show_about(parent) -> None:
    box = QMessageBox(parent)
    box.setWindowTitle("About VideoEditor")
    box.setTextFormat(Qt.TextFormat.RichText)
    box.setText(f"<h3>VideoEditor {__version__}</h3>")
    box.setInformativeText(
        "A multi-track video editor for Windows.<br><br>"
        "Uses FFmpeg 7.1.1, licensed under the GNU GPL version 3, and Qt, licensed under the "
        "GNU LGPL version 3."
    )
    box.exec()

"""Export settings, progress, cancel and result."""

from __future__ import annotations

import os
import subprocess
import time
from fractions import Fraction
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox, QDialog, QFileDialog, QFormLayout, QHBoxLayout, QLabel, QLineEdit, QMessageBox,
    QProgressBar, QPushButton, QSpinBox, QVBoxLayout,
)  # fmt: skip

from ..controllers.export_controller import ExportController
from ..domain.model import Project
from ..services.export import PRESETS, ExportSettings, preflight, preset_size
from .project_dialogs import fps_combo

CUSTOM = "Custom"


def format_eta(seconds: float) -> str:
    seconds = round(seconds)
    if seconds < 60:
        return f"{seconds} s left"
    return f"{seconds // 60} min {seconds % 60:02d} s left"


class ExportDialog(QDialog):
    def __init__(self, project: Project, folder: Path, scratch: str = "", parent=None) -> None:
        super().__init__(parent)
        self.project = project
        self.exporter = ExportController(scratch)
        self.setWindowTitle("Export video")
        self.setMinimumWidth(480)
        settings = project.settings
        self.path = QLineEdit(str(folder / f"{project.name}.mp4"))
        self.browse = QPushButton("Browse…")
        self.browse.clicked.connect(self._browse)
        self.preset = QComboBox()
        self.preset.addItems([*PRESETS, CUSTOM])
        self.preset.setCurrentText("1080p")
        self.width_box = QSpinBox(minimum=16, maximum=8192, singleStep=2)
        self.height_box = QSpinBox(minimum=16, maximum=8192, singleStep=2)
        self.fps = fps_combo(settings.fps)
        self.crf = QSpinBox(minimum=0, maximum=51, toolTip="Lower is better quality and a larger file")
        path_row = QHBoxLayout()
        path_row.addWidget(self.path, 1)
        path_row.addWidget(self.browse)
        size_row = QHBoxLayout()
        size_row.addWidget(self.width_box)
        size_row.addWidget(QLabel("×"))
        size_row.addWidget(self.height_box)
        size_row.addStretch()
        form = QFormLayout()
        form.addRow("Save as", path_row)
        form.addRow("Preset", self.preset)
        form.addRow("Resolution", size_row)
        form.addRow("Frame rate", self.fps)
        form.addRow("Quality (CRF)", self.crf)
        self.notice = QLabel()
        self.notice.setWordWrap(True)
        self.bar = QProgressBar(maximum=1000)
        self.bar.setFormat("%p%")
        self.status = QLabel()
        self.status.setObjectName("hint")
        self.export_button = QPushButton("Export")
        self.export_button.setDefault(True)
        self.folder_button = QPushButton("Open folder")
        self.close_button = QPushButton("Close")
        buttons = QHBoxLayout()
        buttons.addWidget(self.folder_button)
        buttons.addStretch()
        buttons.addWidget(self.close_button)
        buttons.addWidget(self.export_button)
        layout = QVBoxLayout(self)
        layout.setSpacing(12)
        layout.addLayout(form)
        layout.addWidget(self.notice)
        layout.addWidget(self.bar)
        layout.addWidget(self.status)
        layout.addLayout(buttons)
        self.inputs = (self.path, self.browse, self.preset, self.fps)
        self.folder_button.hide()
        self.bar.hide()

        self.preset.currentTextChanged.connect(self._preset_chosen)
        self.export_button.clicked.connect(self.start)
        self.close_button.clicked.connect(self.reject)
        self.folder_button.clicked.connect(self._open_folder)
        self.exporter.progress.connect(self._progress)
        self.exporter.finished.connect(self._finished)
        self.exporter.failed.connect(self._failed)
        self.exporter.cancelled.connect(self._cancelled)
        self._preset_chosen(self.preset.currentText())
        errors, warnings = preflight(project)
        self.export_button.setEnabled(not errors)
        self.notice.setText("\n\n".join(errors or warnings))
        self.notice.setVisible(bool(errors or warnings))

    def _browse(self) -> None:
        path, _ = QFileDialog.getSaveFileName(
            self, "Save video as", self.path.text(), "MP4 video (*.mp4)",
            options=QFileDialog.Option.DontConfirmOverwrite,
        )  # fmt: skip
        if path:
            self.path.setText(path)

    def _preset_chosen(self, name: str) -> None:
        custom = name == CUSTOM
        if not custom:
            preset, settings = PRESETS[name], self.project.settings
            width, height = preset_size(preset, settings.width, settings.height)
            self.width_box.setValue(width)
            self.height_box.setValue(height)
            self.crf.setValue(preset.crf)
        for widget in (self.width_box, self.height_box, self.crf):
            widget.setEnabled(custom)

    def chosen_settings(self) -> ExportSettings:
        preset = PRESETS.get(self.preset.currentText())
        path = self.path.text().strip()
        if not path.lower().endswith(".mp4"):
            path += ".mp4"
        return ExportSettings(
            path=os.path.abspath(path),
            width=self.width_box.value(),
            height=self.height_box.value(),
            fps=Fraction(self.fps.currentData()),
            crf=self.crf.value(),
            max_bitrate_mbps=preset.max_bitrate_mbps if preset else None,
            audio_kbps=preset.audio_kbps if preset else 192,
        )

    def start(self) -> None:
        settings = self.chosen_settings()
        self.path.setText(settings.path)
        if os.path.exists(settings.path):
            answer = QMessageBox.question(
                self, "Replace file?", f"{Path(settings.path).name} already exists. Replace it?"
            )
            if answer != QMessageBox.StandardButton.Yes:
                return
        self._set_busy(True)
        self.bar.setValue(0)
        self.bar.show()
        self.folder_button.hide()
        self.status.setText("Starting…")
        self._started = time.monotonic()
        self.exporter.start(self.project, settings)

    def _set_busy(self, busy: bool) -> None:
        for widget in self.inputs:
            widget.setEnabled(not busy)
        custom = self.preset.currentText() == CUSTOM and not busy
        for widget in (self.width_box, self.height_box, self.crf):
            widget.setEnabled(custom)
        self.export_button.setEnabled(not busy)
        self.close_button.setText("Cancel export" if busy else "Close")
        self.close_button.setEnabled(True)

    def _progress(self, fraction: float) -> None:
        self.bar.setValue(round(fraction * 1000))
        elapsed = time.monotonic() - self._started
        if fraction > 0.01 and elapsed > 1:
            self.status.setText(format_eta(elapsed * (1 - fraction) / fraction))

    def _finished(self, path: str) -> None:
        self._set_busy(False)
        self.bar.setValue(1000)
        self.status.setText(f"Saved {path}")
        self.folder_button.show()

    def _failed(self, message: str) -> None:
        self._set_busy(False)
        self.bar.hide()
        self.status.setText("Export failed. Your project was not changed.")
        QMessageBox.critical(self, "Export failed", message)

    def _cancelled(self) -> None:
        self._set_busy(False)
        self.bar.hide()
        self.status.setText("Export cancelled. The unfinished file was deleted.")

    def _open_folder(self) -> None:
        subprocess.Popen(f'explorer /select,"{os.path.normpath(self.path.text())}"')

    def reject(self) -> None:
        """Close button, Esc and the window's X: cancel first if an export is running."""
        if self.exporter.running:
            self.close_button.setEnabled(False)
            self.status.setText("Cancelling…")
            self.exporter.cancel()
        else:
            super().reject()

    def closeEvent(self, event) -> None:
        if self.exporter.running:
            self.reject()
            event.ignore()
        else:
            super().closeEvent(event)

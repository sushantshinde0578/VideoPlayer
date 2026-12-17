"""New project and project settings dialogs."""

from __future__ import annotations

import os
from fractions import Fraction
from pathlib import Path

from PySide6.QtCore import QStandardPaths
from PySide6.QtWidgets import (
    QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout, QHBoxLayout, QLabel, QLineEdit,
    QMessageBox, QPushButton, QSpinBox, QVBoxLayout,
)  # fmt: skip

from ..domain.model import Project, ProjectSettings
from ..services.project_storage import PROJECT_SUFFIX

FRAME_RATES = {
    "23.976": "24000/1001", "24": "24", "25": "25", "29.97": "30000/1001", "30": "30",
    "50": "50", "59.94": "60000/1001", "60": "60",
}  # fmt: skip
RESOLUTIONS = {
    "1920 × 1080 (Full HD)": (1920, 1080),
    "1280 × 720 (HD)": (1280, 720),
    "3840 × 2160 (4K)": (3840, 2160),
    "1080 × 1920 (Vertical)": (1080, 1920),
    "1080 × 1080 (Square)": (1080, 1080),
}
SAMPLE_RATES = (44100, 48000)
_FORBIDDEN = set('<>:"/\\|?*')


def fps_combo(current: Fraction) -> QComboBox:
    combo = QComboBox()
    for label, value in FRAME_RATES.items():
        combo.addItem(f"{label} fps", value)
    index = combo.findData(str(current))
    if index < 0:
        combo.addItem(f"{float(current):.3f} fps", str(current))
        index = combo.count() - 1
    combo.setCurrentIndex(index)
    return combo


def default_folder() -> Path:
    movies = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.MoviesLocation)
    return Path(movies or Path.home()) / "VideoEditor"


class NewProjectDialog(QDialog):
    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("New project")
        self.setMinimumWidth(460)
        self.project: Project | None = None
        self.path: Path | None = None
        self.name = QLineEdit("My video")
        self.name.selectAll()
        self.folder = QLineEdit(str(default_folder()))
        browse = QPushButton("Browse…")
        browse.clicked.connect(self._browse)
        self.resolution = QComboBox()
        for label, size in RESOLUTIONS.items():
            self.resolution.addItem(label, size)
        self.fps = fps_combo(Fraction(30))
        row = QHBoxLayout()
        row.addWidget(self.folder, 1)
        row.addWidget(browse)
        form = QFormLayout()
        form.addRow("Name", self.name)
        form.addRow("Location", row)
        form.addRow("Resolution", self.resolution)
        form.addRow("Frame rate", self.fps)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
        create = buttons.addButton("Create project", QDialogButtonBox.ButtonRole.AcceptRole)
        create.setDefault(True)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        layout.addLayout(form)
        layout.addWidget(buttons)

    def _browse(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Project location", self.folder.text())
        if folder:
            self.folder.setText(os.path.normpath(folder))

    def accept(self) -> None:
        name = self.name.text().strip().rstrip(".")
        if not name or _FORBIDDEN & set(name):
            QMessageBox.warning(self, "Project name", 'Enter a name without < > : " / \\ | ? *')
            return
        path = Path(self.folder.text().strip() or default_folder()) / (name + PROJECT_SUFFIX)
        if path.exists():
            answer = QMessageBox.question(
                self, "Replace project?", f"{path.name} already exists there. Replace it?"
            )
            if answer != QMessageBox.StandardButton.Yes:
                return
        width, height = self.resolution.currentData()
        settings = ProjectSettings(width, height, Fraction(self.fps.currentData()))
        self.project, self.path = Project.new(name, settings), path
        super().accept()


class ProjectSettingsDialog(QDialog):
    def __init__(self, settings: ProjectSettings, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Project settings")
        self.original = settings
        self.width_box = QSpinBox(minimum=16, maximum=8192, singleStep=2, value=settings.width)
        self.height_box = QSpinBox(minimum=16, maximum=8192, singleStep=2, value=settings.height)
        self.fps = fps_combo(settings.fps)
        self.rate = QComboBox()
        for rate in sorted({*SAMPLE_RATES, settings.sample_rate}):
            self.rate.addItem(f"{rate:,} Hz", rate)
        self.rate.setCurrentIndex(self.rate.findData(settings.sample_rate))
        note = QLabel("Changing the frame rate keeps clips at the same time, rounded to the nearest frame.")
        note.setObjectName("hint")
        note.setWordWrap(True)
        form = QFormLayout()
        form.addRow("Width", self.width_box)
        form.addRow("Height", self.height_box)
        form.addRow("Frame rate", self.fps)
        form.addRow("Audio sample rate", self.rate)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        layout.addLayout(form)
        layout.addWidget(note)
        layout.addWidget(buttons)

    def chosen(self) -> ProjectSettings:
        return ProjectSettings(
            self.width_box.value(), self.height_box.value(), Fraction(self.fps.currentData()),
            self.rate.currentData(), self.original.audio_channels,
        )  # fmt: skip

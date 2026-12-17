"""Preview picture with transport controls."""

from __future__ import annotations

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QImage, QPainter
from PySide6.QtWidgets import QComboBox, QHBoxLayout, QLabel, QToolButton, QVBoxLayout, QWidget

from ..controllers.playback import PlaybackController
from ..domain.time import format_timecode
from ..services.settings import PREVIEW_QUALITIES, Settings
from . import theme


class _Screen(QWidget):
    def __init__(self) -> None:
        super().__init__()
        self.image: QImage | None = None
        self.setMinimumSize(240, 135)
        self.setAccessibleName("Preview picture")

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.fillRect(self.rect(), theme.color("bg"))
        if self.image is None:
            return
        ratio = min(self.width() / self.image.width(), self.height() / self.image.height())
        w, h = self.image.width() * ratio, self.image.height() * ratio
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        painter.drawImage(QRectF((self.width() - w) / 2, (self.height() - h) / 2, w, h), self.image)


class PreviewPanel(QWidget):
    def __init__(self, playback: PlaybackController, settings: Settings) -> None:
        super().__init__()
        self.playback, self.settings = playback, settings
        self.screen_widget = _Screen()
        self.timecode = QLabel("00:00:00:00")
        self.timecode.setObjectName("timecode")
        self.total = QLabel()
        self.total.setObjectName("hint")
        self.quality = QComboBox(toolTip="Preview quality. Exports always use full quality.")
        self.quality.addItems(list(PREVIEW_QUALITIES))
        self.quality.setAccessibleName("Preview quality")
        self.quality.setCurrentText(settings.preview_quality)
        self.quality.currentTextChanged.connect(self._quality_chosen)
        self.buttons: dict[str, QToolButton] = {}
        controls = QHBoxLayout()
        controls.setContentsMargins(10, 4, 10, 8)
        controls.addWidget(self.timecode)
        controls.addWidget(self.total)
        controls.addStretch()
        for name, tip, action in (
            ("prev", "Previous frame (Left)", lambda: playback.step(-1)),
            ("play", "Play or pause (Space)", playback.toggle),
            ("stop", "Stop and return to start", playback.stop),
            ("next", "Next frame (Right)", lambda: playback.step(1)),
            ("loop", "Loop playback", None),
        ):
            button = QToolButton(toolTip=tip)
            button.setAccessibleName(tip)
            if action:
                button.clicked.connect(action)
            self.buttons[name] = button
            controls.addWidget(button)
        self.buttons["loop"].setCheckable(True)
        self.buttons["loop"].toggled.connect(lambda on: setattr(playback, "loop", on))
        controls.addStretch()
        controls.addWidget(self.quality)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.screen_widget, 1)
        layout.addLayout(controls)
        playback.frame_ready.connect(self._show)
        playback.position_changed.connect(self._update_time)
        playback.state_changed.connect(self.refresh)
        self.refresh()

    def _quality_chosen(self, name: str) -> None:
        self.settings.preview_quality = name
        self.settings.save()
        self.playback.set_quality(PREVIEW_QUALITIES[name])

    def _show(self, image: QImage) -> None:
        self.screen_widget.image = image
        self.screen_widget.update()

    def _update_time(self) -> None:
        if project := self.playback.project:
            fps = project.settings.fps
            self.timecode.setText(format_timecode(self.playback.position, fps))
            speed = self.playback.speed
            shuttle = f"   {speed}×" if speed not in (0, 1) else ""
            self.total.setText(f"/ {format_timecode(project.sequence.duration, fps)}{shuttle}")

    def refresh(self) -> None:
        """Update icons and labels after a state or theme change."""
        for name, button in self.buttons.items():
            button.setIcon(theme.icon("pause" if name == "play" and self.playback.playing else name))
        self._update_time()

"""Time ruler above the tracks; click or drag to move the playhead."""

from __future__ import annotations

from PySide6.QtCore import QPointF, Qt, Signal
from PySide6.QtGui import QPainter, QPolygonF
from PySide6.QtWidgets import QWidget

from ...domain.time import format_timecode, nominal_rate
from .. import theme
from .view_state import ViewState

HEIGHT = 30
MIN_LABEL_GAP = 96


def tick_step(zoom: float, rate: int) -> int:
    """Frames between labels, using round time values."""
    steps = [1, 2, 5, 10, *(rate * s for s in (1, 2, 5, 10, 15, 30, 60, 120, 300, 600, 1800, 3600))]
    return next((s for s in steps if s * zoom >= MIN_LABEL_GAP), steps[-1])


class Ruler(QWidget):
    seek_requested = Signal(int)

    def __init__(self, view: ViewState) -> None:
        super().__init__()
        self.view = view
        self.fps = None
        self.playhead = 0
        self.setFixedHeight(HEIGHT)
        self.setToolTip("Click or drag to move the playhead")
        view.changed.connect(self.update)

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.fillRect(self.rect(), theme.color("panel"))
        if self.fps is None:
            return
        step = tick_step(self.view.zoom, nominal_rate(self.fps))
        frame = self.view.frame_at(0) // step * step
        while (x := self.view.x_of(frame)) < self.width():
            painter.setPen(theme.color("line"))
            painter.drawLine(QPointF(x, HEIGHT - 10), QPointF(x, HEIGHT))
            for i in range(1, 5):
                minor = x + i * step * self.view.zoom / 5
                painter.drawLine(QPointF(minor, HEIGHT - 4), QPointF(minor, HEIGHT))
            painter.setPen(theme.color("muted"))
            painter.drawText(QPointF(x + 4, HEIGHT - 12), format_timecode(frame, self.fps))
            frame += step
        x = self.view.x_of(self.playhead)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(theme.color("accent"))
        painter.drawPolygon(
            QPolygonF([QPointF(x - 6, HEIGHT - 12), QPointF(x + 6, HEIGHT - 12), QPointF(x, HEIGHT)])
        )

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self.seek_requested.emit(self.view.frame_at(event.position().x()))

    def mouseMoveEvent(self, event) -> None:
        if event.buttons() & Qt.MouseButton.LeftButton:
            self.seek_requested.emit(self.view.frame_at(event.position().x()))

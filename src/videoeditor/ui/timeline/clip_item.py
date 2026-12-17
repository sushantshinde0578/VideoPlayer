"""Draws a clip on the timeline."""

from __future__ import annotations

import numpy as np
from PySide6.QtCore import QLineF, QPointF, QRectF, Qt
from PySide6.QtGui import QBrush, QPainter, QPen, QPolygonF

from ...domain.model import Clip, Project
from ...services.thumbnails import PEAKS_PER_SECOND
from .. import theme

HEADER = 18
CLIP_COLORS = {"video": "video", "image": "image", "audio": "audio", "text": "text_clip"}


def paint_clip(
    painter: QPainter, project: Project, clip: Clip, rect: QRectF, zoom: float, visible: QRectF,
    selected: bool = False, offline: bool = False, peaks: np.ndarray | None = None,
) -> None:  # fmt: skip
    kind = project.clip_kind(clip)
    shown = rect.intersected(visible)
    if shown.isEmpty():
        return
    painter.save()
    painter.setClipRect(shown)
    base = theme.color(CLIP_COLORS[kind])
    painter.fillRect(rect, base)
    if peaks is not None and kind == "audio":
        _paint_waveform(painter, project, clip, rect, shown, zoom, peaks)
    painter.fillRect(QRectF(rect.left(), rect.top(), rect.width(), HEADER), base.darker(125))
    _paint_fades(painter, clip, rect, zoom)
    if clip.transition_in:
        box = QRectF(rect.left(), rect.top() + HEADER, clip.transition_in.duration * zoom, rect.height())
        shade = theme.color("clip_text")
        shade.setAlpha(70)
        painter.fillRect(box, shade)
        painter.setPen(QPen(theme.color("clip_text"), 1))
        painter.drawLine(box.bottomLeft(), box.topRight())
    if offline:
        painter.fillRect(rect, QBrush(theme.color("danger"), Qt.BrushStyle.BDiagPattern))
    if rect.width() > 24:
        painter.setPen(theme.color("clip_text"))
        # Keep the name in view while a long clip is scrolled.
        text_rect = QRectF(shown.left() + 6, rect.top(), shown.right() - shown.left() - 10, HEADER)
        name = ("Offline: " if offline else "") + project.clip_name(clip)
        name = painter.fontMetrics().elidedText(
            name, Qt.TextElideMode.ElideRight, max(0, int(text_rect.width()))
        )
        painter.drawText(text_rect, Qt.AlignmentFlag.AlignVCenter, name)
    painter.setBrush(Qt.BrushStyle.NoBrush)
    border = theme.color("accent") if selected else base.darker(160)
    painter.setPen(QPen(border, 2 if selected else 1))
    inset = 1 if selected else 0.5
    painter.drawRect(rect.adjusted(inset, inset, -inset, -inset))
    painter.restore()


def _paint_fades(painter: QPainter, clip: Clip, rect: QRectF, zoom: float) -> None:
    painter.setPen(Qt.PenStyle.NoPen)
    shade = theme.color("bg")
    shade.setAlpha(140)
    painter.setBrush(shade)
    top = rect.top() + HEADER
    if clip.fade_in:
        x = rect.left() + clip.fade_in * zoom
        corners = [QPointF(rect.left(), top), QPointF(x, top), QPointF(rect.left(), rect.bottom())]
        painter.drawPolygon(QPolygonF(corners))
    if clip.fade_out:
        x = rect.right() - clip.fade_out * zoom
        corners = [QPointF(x, top), QPointF(rect.right(), top), QPointF(rect.right(), rect.bottom())]
        painter.drawPolygon(QPolygonF(corners))


def _paint_waveform(painter, project, clip, rect, shown, zoom, peaks) -> None:
    columns = np.arange(int(shown.left()), int(shown.right()) + 1)
    per_pixel = PEAKS_PER_SECOND / (float(project.settings.fps) * zoom)
    first = clip.source_in / float(project.settings.fps) * PEAKS_PER_SECOND
    edges = first + (np.append(columns, columns[-1] + 1) - rect.left()) * per_pixel
    edges = np.clip(edges.astype(int), 0, len(peaks) - 1)
    levels = np.maximum.reduceat(peaks, edges)[:-1] * clip.volume
    body = rect.height() - HEADER - 4
    middle = rect.top() + HEADER + 2 + body / 2
    half = np.clip(levels, 0.01, 1) * body / 2
    painter.setPen(theme.color("wave"))
    painter.drawLines([QLineF(x, middle - h, x, middle + h) for x, h in zip(columns.tolist(), half.tolist())])

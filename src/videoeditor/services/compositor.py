"""Draws the preview frame with Qt. Also renders titles and images used by export."""

from __future__ import annotations

import logging
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageOps
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QImage, QPainter

from ..domain.effects import TextProps
from ..domain.model import Asset, Clip, Project
from ..domain.plan import VisualSegment, fade_alpha, visual_segments
from ..domain.transitions import blend_weights
from .ffmpeg_runner import FFmpegError
from .frame_cache import FrameProvider
from .media_graph import fitted_size

log = logging.getLogger(__name__)

# PRD 6.5: the MVP preview decodes at most two video layers at once. Images and
# titles need no decoding, so they are always drawn.
MAX_VIDEO_LAYERS = 2

PREMULTIPLIED = QImage.Format.Format_ARGB32_Premultiplied


@lru_cache(maxsize=64)
def render_text(text: TextProps, width: int, height: int, project_height: int) -> QImage:
    """A transparent frame-sized image containing the title."""
    image = QImage(width, height, PREMULTIPLIED)
    image.fill(Qt.GlobalColor.transparent)
    ratio = height / project_height
    font = QFont(text.font_family)
    font.setPixelSize(max(1, round(text.font_size * ratio)))
    font.setHintingPreference(QFont.HintingPreference.PreferNoHinting)
    metrics = QFontMetricsF(font)
    lines = text.content.split("\n")
    widths = [metrics.horizontalAdvance(line) for line in lines]
    block_w, block_h = max(widths), metrics.lineSpacing() * len(lines)
    left = width / 2 * (1 + text.position[0]) - block_w / 2
    top = height / 2 * (1 + text.position[1]) - block_h / 2
    painter = QPainter(image)
    painter.setRenderHints(
        QPainter.RenderHint.Antialiasing | QPainter.RenderHint.TextAntialiasing
    )
    if text.background:
        pad = font.pixelSize() * 0.3
        box = QRectF(left - pad, top - pad / 2, block_w + 2 * pad, block_h + pad)
        painter.fillRect(box, QColor(text.background))
    painter.setFont(font)
    painter.setPen(QColor(text.color))
    for i, (line, line_w) in enumerate(zip(lines, widths)):
        indent = {"left": 0, "center": (block_w - line_w) / 2, "right": block_w - line_w}[text.align]
        baseline = top + metrics.ascent() + i * metrics.lineSpacing()
        painter.drawText(QPointF(left + indent, baseline), line)
    painter.end()
    return image


def upright_image(path: str) -> Image.Image:
    """Load a picture with its EXIF rotation applied."""
    with Image.open(path) as source:
        return ImageOps.exif_transpose(source).convert("RGBA")


@lru_cache(maxsize=16)
def _load_image(path: str, mtime: float, max_side: int) -> QImage:
    picture = upright_image(path)
    picture.thumbnail((max_side, max_side))
    data = picture.tobytes()
    image = QImage(
        data, picture.width, picture.height, picture.width * 4, QImage.Format.Format_RGBA8888
    )
    return image.convertToFormat(PREMULTIPLIED)  # copies, so `data` may be freed


class Compositor:
    """Renders timeline frames. One instance per thread (it owns decoder processes)."""

    def __init__(self, provider: FrameProvider) -> None:
        self.provider = provider
        self.reverse = False

    def render(self, project: Project, frame: int, size: tuple[int, int]) -> QImage:
        canvas = QImage(*size, QImage.Format.Format_RGB32)
        canvas.fill(Qt.GlobalColor.black)
        active = [s for s in visual_segments(project) if s.start <= frame < s.end]
        active = self._limit_layers(project, active)
        painter = QPainter(canvas)
        try:
            for segment in active:
                if segment.transition is None:
                    self._draw_clip(painter, project, segment.clip, frame, size)
                else:
                    painter.drawImage(0, 0, self._blend(project, segment, frame, size))
        finally:
            painter.end()
        return canvas

    def prepare(self, project: Project, start: int, end: int, size: tuple[int, int]) -> None:
        """Open decoders for clips that begin within [start, end)."""
        for segment in visual_segments(project):
            clip = segment.clip
            if segment.start == clip.start and start <= clip.start < end and clip.text is None:
                asset = project.assets[clip.asset_id]
                if asset.kind == "video" and Path(asset.path).is_file():
                    self.provider.prepare(
                        asset, clip.source_in, project.settings.fps, self._decode_size(asset, size)
                    )

    @staticmethod
    def _limit_layers(project: Project, active: list[VisualSegment]) -> list[VisualSegment]:
        kept, used = [], 0
        for segment in reversed(active):  # front first
            clips = [c for c in (segment.clip, segment.outgoing) if c is not None]
            videos = sum(project.clip_kind(c) == "video" for c in clips)
            if videos and used + videos > MAX_VIDEO_LAYERS:
                continue
            used += videos
            kept.append(segment)
        return kept[::-1]

    def _blend(self, project: Project, segment: VisualSegment, frame: int, size) -> QImage:
        out, colour, incoming = blend_weights(
            segment.transition.kind, frame - segment.start, segment.transition.duration
        )
        result = QImage(*size, PREMULTIPLIED)
        result.fill(Qt.GlobalColor.transparent)
        painter = QPainter(result)
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Plus)
        for clip, weight in ((segment.outgoing, out), (segment.clip, incoming)):
            if weight > 0:
                layer = QImage(*size, PREMULTIPLIED)
                layer.fill(Qt.GlobalColor.transparent)
                layer_painter = QPainter(layer)
                self._draw_clip(layer_painter, project, clip, frame, size)
                # Scale the layer first: Plus clips to white before applying painter opacity.
                layer_painter.setCompositionMode(
                    QPainter.CompositionMode.CompositionMode_DestinationIn
                )
                layer_painter.fillRect(layer.rect(), QColor.fromRgbF(0, 0, 0, weight))
                layer_painter.end()
                painter.drawImage(0, 0, layer)
        if colour > 0:
            level = 1.0 if segment.transition.kind == "fade_white" else 0.0
            painter.fillRect(result.rect(), QColor.fromRgbF(level, level, level, colour))
        painter.end()
        return result

    @staticmethod
    def _decode_size(asset: Asset, size: tuple[int, int]) -> tuple[int, int]:
        w, h = fitted_size((asset.width, asset.height), size, 1.0)
        return min(w, asset.width), min(h, asset.height)

    def _picture(self, project: Project, clip: Clip, frame: int, size) -> QImage | None:
        if clip.text is not None:
            return render_text(clip.text, *size, project.settings.height)
        asset = project.assets[clip.asset_id]
        try:
            if asset.kind == "image":
                return _load_image(asset.path, asset.file_mtime, 2 * max(size))
            if not Path(asset.path).is_file():
                return None
            decode = self._decode_size(asset, size)
            data = self.provider.get(
                asset, clip.source_in + frame - clip.start, project.settings.fps, decode, self.reverse
            )
        except (OSError, FFmpegError) as e:
            log.error("Cannot draw %s: %s", asset.path, e)
            return None
        if data is None:
            return None
        image = QImage(data, *decode, decode[0] * 4, QImage.Format.Format_RGB32)
        image._pixels = data  # keep the buffer alive as long as the image
        return image

    def _draw_clip(self, painter: QPainter, project: Project, clip: Clip, frame: int, size) -> None:
        opacity = clip.opacity * fade_alpha(clip, frame - clip.start)
        if opacity <= 0:
            return
        picture = self._picture(project, clip, frame, size)
        if picture is None:
            return
        if clip.text is not None:
            content, source = size, QRectF(picture.rect())
        else:
            asset = project.assets[clip.asset_id]
            left, top, right, bottom = clip.crop
            content = (asset.width - left - right, asset.height - top - bottom)
            sx, sy = picture.width() / asset.width, picture.height() / asset.height
            source = QRectF(left * sx, top * sy, content[0] * sx, content[1] * sy)
        w, h = fitted_size(content, size, clip.scale)
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        painter.setOpacity(opacity)
        painter.translate(size[0] / 2 * (1 + clip.position[0]), size[1] / 2 * (1 + clip.position[1]))
        painter.rotate(clip.rotation)
        painter.drawImage(QRectF(-w / 2, -h / 2, w, h), picture, source)
        painter.restore()

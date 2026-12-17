"""The track area: draws clips and handles selecting, dragging, trimming and dropping.

Drags only change a ghost on screen; one command runs when the mouse is released.
"""

from __future__ import annotations

from dataclasses import dataclass, replace

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QToolTip, QWidget

from ...commands.timeline_cmds import InsertClip, MoveClips, TrimClip, trim_limits
from ...controllers.project_controller import ProjectController
from ...domain.model import Clip, Track
from ...domain.time import format_timecode
from .. import theme
from .clip_item import paint_clip
from .view_state import ViewState

ASSET_MIME = "application/x-videoeditor-assets"
SNAP_PIXELS = 8
EDGE_PIXELS = 7


@dataclass
class _Press:
    """Mouse button is down; not yet a drag until it moves a few pixels."""

    pos: QPointF
    frame: int
    clip: Clip | None
    edge: str | None
    collapse: bool = False  # a plain click on a multi-selection reduces it to this clip


@dataclass
class _Drag:
    kind: str  # "move", "trim" or "band"
    delta: int = 0
    target: str | None = None  # track id when moving to another track
    problem: str | None = None
    band: QRectF | None = None


class TimelineCanvas(QWidget):
    seek_requested = Signal(int)
    zoom_requested = Signal(float, float)  # factor, anchor x
    scroll_requested = Signal(int, int)  # dx, dy in pixels
    context_requested = Signal(object)  # global position

    def __init__(self, controller: ProjectController, view: ViewState) -> None:
        super().__init__()
        self.controller, self.view = controller, view
        self.playhead = 0
        self.snapping = True
        self._press: _Press | None = None
        self._drag: _Drag | None = None
        self._snap_frame: int | None = None
        self._drop: tuple[list[tuple[Track, Clip]], str | None] | None = None
        self.setMouseTracking(True)
        self.setAcceptDrops(True)
        self.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
        self.setMinimumHeight(80)
        self.setAccessibleName("Timeline")
        view.changed.connect(self.update)

    # --- geometry --------------------------------------------------------

    def clip_rect(self, clip: Clip, top: float, height: float) -> QRectF:
        return QRectF(self.view.x_of(clip.start), top, clip.duration * self.view.zoom, height)

    def rect_for(self, clip_id: str) -> QRectF | None:
        for track, top, height in self.view.rows():
            for clip in track.clips:
                if clip.id == clip_id:
                    return self.clip_rect(clip, top, height)
        return None

    def hit(self, pos: QPointF) -> tuple[Track | None, Clip | None, str | None]:
        """(track, clip, edge) under a point."""
        for track, top, height in self.view.rows():
            if not top <= pos.y() < top + height:
                continue
            for clip in track.clips:
                rect = self.clip_rect(clip, top, height)
                if rect.left() <= pos.x() < rect.right():
                    grip = min(EDGE_PIXELS, rect.width() / 4)
                    if pos.x() - rect.left() < grip:
                        return track, clip, "start"
                    if rect.right() - pos.x() <= grip:
                        return track, clip, "end"
                    return track, clip, None
            return track, None, None
        return None, None, None

    def snap(self, edges: list[int], exclude: set[str]) -> int:
        """Frames to add so that one of `edges` lands on a nearby cut or the playhead."""
        self._snap_frame = None
        if not self.snapping:
            return 0
        targets = {0, self.playhead}
        for _, clip in self.controller.project.sequence.all_clips():
            if clip.id not in exclude:
                targets |= {clip.start, clip.end}
        best = min(((t - e, t) for e in edges for t in targets), key=lambda p: abs(p[0]), default=None)
        if best is None or abs(best[0]) * self.view.zoom > SNAP_PIXELS:
            return 0
        self._snap_frame = best[1]
        return best[0]

    # --- painting --------------------------------------------------------

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.fillRect(self.rect(), theme.color("bg"))
        project = self.controller.project
        if project is None:
            return
        visible = QRectF(event.rect())
        moving = self._drag is not None and self._drag.kind == "move"
        for row, (track, top, height) in enumerate(self.view.rows()):
            if top + height < 0 or top > self.height():
                continue
            lane = QRectF(0, top, self.width(), height)
            painter.fillRect(lane, theme.color("lane_alt" if row % 2 else "lane"))
            painter.setOpacity(1.0 if track.visible else 0.4)
            for clip in track.clips:
                selected = clip.id in self.controller.selection
                if moving and selected:
                    painter.setOpacity(0.3)
                elif self._drag and self._drag.kind == "trim" and clip.id == self._press.clip.id:
                    clip = self._trimmed(clip)
                self._paint_one(painter, clip, top, height, selected, visible)
                painter.setOpacity(1.0 if track.visible else 0.4)
            painter.setOpacity(1.0)
            if track.locked:
                tint = QColor(theme.color("bg"))
                tint.setAlpha(120)
                painter.fillRect(lane, tint)
        if not any(track.clips for track in project.sequence.tracks):
            painter.setPen(theme.color("muted"))
            painter.drawText(
                self.rect(), Qt.AlignmentFlag.AlignCenter, "Drag media from the bin onto a track"
            )
        if moving:
            self._paint_move_ghosts(painter, visible)
        if self._drop:
            clips, problem = self._drop
            self._paint_ghosts(painter, clips, problem, visible)
        if self._snap_frame is not None:
            x = self.view.x_of(self._snap_frame)
            painter.setPen(QPen(theme.color("text"), 1, Qt.PenStyle.DashLine))
            painter.drawLine(QPointF(x, 0), QPointF(x, self.height()))
        if self._drag and self._drag.band:
            fill = QColor(theme.color("accent"))
            fill.setAlpha(40)
            painter.fillRect(self._drag.band, fill)
            painter.setPen(theme.color("accent"))
            painter.drawRect(self._drag.band)
        x = self.view.x_of(self.playhead)
        painter.setPen(QPen(theme.color("accent"), 1.5))
        painter.drawLine(QPointF(x, 0), QPointF(x, self.height()))

    def _paint_one(self, painter, clip, top, height, selected, visible) -> None:
        controller = self.controller
        rect = self.clip_rect(clip, top, height)
        if not rect.intersects(visible):
            return
        asset = controller.project.assets.get(clip.asset_id)
        peaks = controller.waveform(asset) if asset and asset.kind == "audio" else None
        offline = clip.asset_id in controller.offline
        paint_clip(
            painter, controller.project, clip, rect, self.view.zoom, visible, selected, offline, peaks
        )

    def _paint_ghosts(self, painter, clips: list[tuple[Track, Clip]], problem, visible) -> None:
        rows = {t.id: (top, h) for t, top, h in self.view.rows()}
        for track, clip in clips:
            if track.id not in rows:
                continue
            top, height = rows[track.id]
            painter.setOpacity(0.75)
            self._paint_one(painter, clip, top, height, True, visible)
            painter.setOpacity(1.0)
            if problem:
                tint = QColor(theme.color("danger"))
                tint.setAlpha(130)
                painter.fillRect(self.clip_rect(clip, top, height), tint)

    def _paint_move_ghosts(self, painter, visible) -> None:
        sequence = self.controller.project.sequence
        ghosts = []
        for track, clip in sequence.all_clips():
            if clip.id in self.controller.selection:
                home = sequence.track(self._drag.target) if self._drag.target else track
                ghosts.append((home, replace(clip, start=clip.start + self._drag.delta)))
        self._paint_ghosts(painter, ghosts, self._drag.problem, visible)

    def _trimmed(self, clip: Clip) -> Clip:
        d = self._drag.delta
        if self._press.edge == "end":
            return replace(clip, duration=clip.duration + d)
        source_in = clip.source_in + d if self.controller.project.clip_source_length(clip) else 0
        return replace(clip, start=clip.start + d, duration=clip.duration - d, source_in=source_in)

    # --- mouse -----------------------------------------------------------

    def mousePressEvent(self, event) -> None:
        if self.controller.project is None or event.button() == Qt.MouseButton.MiddleButton:
            return
        pos = event.position()
        _, clip, edge = self.hit(pos)
        selection = self.controller.selection
        additive = event.modifiers() & (
            Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier
        )
        collapse = False
        if clip is None:
            if not additive:
                self.controller.select(set())
        elif additive and event.modifiers() & Qt.KeyboardModifier.ShiftModifier:
            self._select_range(clip)
        elif additive:
            self.controller.select(selection ^ {clip.id})
        elif clip.id not in selection:
            self.controller.select({clip.id})
        else:
            collapse = len(selection) > 1
        if event.button() == Qt.MouseButton.RightButton:
            self.context_requested.emit(event.globalPosition().toPoint())
            return
        self._press = _Press(pos, self.view.frame_at(pos.x()), clip, edge, collapse)

    def _select_range(self, clip: Clip) -> None:
        """Shift+click selects everything on the track between the selection and the clip."""
        track, _ = self.controller.project.sequence.find_clip(clip.id)
        chosen = [c for c in track.clips if c.id in self.controller.selection] or [clip]
        low = min(c.start for c in [*chosen, clip])
        high = max(c.end for c in [*chosen, clip])
        between = {c.id for c in track.clips if c.start >= low and c.end <= high}
        self.controller.select(self.controller.selection | between)

    def mouseMoveEvent(self, event) -> None:
        pos = event.position()
        if self._press is None or not event.buttons() & Qt.MouseButton.LeftButton:
            _, clip, edge = self.hit(pos)
            shape = Qt.CursorShape.SizeHorCursor if edge else Qt.CursorShape.ArrowCursor
            self.setCursor(shape)
            return
        if self._drag is None:
            if (pos - self._press.pos).manhattanLength() < 4:
                return
            self._begin_drag()
            if self._drag is None:
                return
        update = {"move": self._update_move, "trim": self._update_trim, "band": self._update_band}
        update[self._drag.kind](event)
        self.update()

    def _begin_drag(self) -> None:
        press = self._press
        if press.clip is None:
            self._drag = _Drag("band")
        elif press.edge:
            self._drag = _Drag("trim")
        elif press.clip.id in self.controller.selection:
            self._drag = _Drag("move")

    def _update_move(self, event) -> None:
        drag, press = self._drag, self._press
        selection = self.controller.selection
        clips = [c for _, c in self.controller.project.sequence.all_clips() if c.id in selection]
        delta = round((event.position().x() - press.pos.x()) / self.view.zoom)
        delta = max(delta, -min(c.start for c in clips))
        delta += self.snap([e + delta for c in clips for e in (c.start, c.end)], selection)
        drag.delta = max(delta, -min(c.start for c in clips))
        drag.target = None
        over = self.view.track_at(event.position().y())
        home, _ = self.controller.project.sequence.find_clip(press.clip.id)
        if len(clips) == 1 and over is not None and over.id != home.id:
            drag.target = over.id
        drag.problem = self.controller.can_execute(MoveClips(selection, drag.delta, drag.target))
        self.setCursor(
            Qt.CursorShape.ForbiddenCursor if drag.problem else Qt.CursorShape.ClosedHandCursor
        )

    def _update_trim(self, event) -> None:
        project, press = self.controller.project, self._press
        track, clip = project.sequence.find_clip(press.clip.id)
        low, high = trim_limits(project, track, clip, press.edge)
        delta = round((event.position().x() - press.pos.x()) / self.view.zoom)
        edge = clip.start if press.edge == "start" else clip.end
        delta += self.snap([edge + delta], {clip.id})
        self._drag.delta = min(high, max(low, delta))
        new = self._trimmed(clip)
        source = new.source_in if press.edge == "start" else new.source_in + new.duration
        fps = project.settings.fps
        QToolTip.showText(
            event.globalPosition().toPoint(),
            f"Source {format_timecode(source, fps)}\nLength {format_timecode(new.duration, fps)}",
            self,
        )

    def _update_band(self, event) -> None:
        self._drag.band = QRectF(self._press.pos, event.position()).normalized()
        hits = {
            clip.id
            for track, top, height in self.view.rows()
            if not track.locked
            for clip in track.clips
            if self.clip_rect(clip, top, height).intersects(self._drag.band)
        }
        self.controller.select(hits)

    def mouseReleaseEvent(self, event) -> None:
        press, drag = self._press, self._drag
        self._press = self._drag = self._snap_frame = None
        self.unsetCursor()
        if press is None or event.button() != Qt.MouseButton.LeftButton:
            self.update()
            return
        if drag is None:
            if press.clip is None:
                self.seek_requested.emit(press.frame)
            elif press.collapse:
                self.controller.select({press.clip.id})
        elif drag.kind == "move" and (drag.delta or drag.target):
            self.controller.execute(MoveClips(self.controller.selection, drag.delta, drag.target))
        elif drag.kind == "trim" and drag.delta:
            self.controller.execute(TrimClip(press.clip.id, press.edge, drag.delta))
        self.update()

    def keyPressEvent(self, event) -> None:
        if event.key() == Qt.Key.Key_Escape and self._drag:
            self._press = self._drag = self._snap_frame = None
            self.unsetCursor()
            self.update()
        else:
            super().keyPressEvent(event)

    def wheelEvent(self, event) -> None:
        modifiers = event.modifiers()
        step = event.angleDelta().y() or event.angleDelta().x()
        if modifiers & Qt.KeyboardModifier.ControlModifier:
            self.zoom_requested.emit(1.25 ** (step / 120), event.position().x())
        elif modifiers & Qt.KeyboardModifier.ShiftModifier or not event.angleDelta().y():
            self.scroll_requested.emit(-step, 0)
        else:
            self.scroll_requested.emit(0, -step // 2)
        event.accept()

    # --- dropping assets from the bin ------------------------------------

    def _plan_drop(self, event) -> None:
        """Work out where dragged assets would land, one after another."""
        project = self.controller.project
        track = self.view.track_at(event.position().y())
        ids = bytes(event.mimeData().data(ASSET_MIME)).decode().split(",")
        assets = [project.assets[i] for i in ids if i in project.assets]
        if track is None or not assets:
            self._drop = None
            return
        first = self.controller.make_clip(assets[0], self.view.frame_at(event.position().x()))
        at = max(0, first.start + self.snap([first.start, first.end], set()))
        clips = []
        for asset in assets:
            clip = self.controller.make_clip(asset, at)
            clips.append((track, clip))
            at = clip.end
        ripple = bool(event.modifiers() & Qt.KeyboardModifier.ControlModifier)
        problems = [self.controller.can_execute(InsertClip(t.id, c, ripple)) for t, c in clips]
        self._drop = clips, next((p for p in problems if p), None)

    def dragEnterEvent(self, event) -> None:
        if self.controller.project and event.mimeData().hasFormat(ASSET_MIME):
            event.acceptProposedAction()

    def dragMoveEvent(self, event) -> None:
        self._plan_drop(event)
        if self._drop and not self._drop[1]:
            event.acceptProposedAction()
        else:
            event.ignore()
            if self._drop:
                self.controller.message.emit(self._drop[1].replace("\n", " "))
        self.update()

    def dragLeaveEvent(self, event) -> None:
        self._drop = self._snap_frame = None
        self.update()

    def dropEvent(self, event) -> None:
        self._plan_drop(event)
        drop, self._drop, self._snap_frame = self._drop, None, None
        if drop:
            ripple = bool(event.modifiers() & Qt.KeyboardModifier.ControlModifier)
            added = {c.id for t, c in drop[0] if self.controller.execute(InsertClip(t.id, c, ripple))}
            self.controller.select(added)
            event.acceptProposedAction()
        self.update()

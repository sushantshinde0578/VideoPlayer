"""Timeline panel: toolbar, ruler, track headers, canvas and scroll bars."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QGridLayout, QScrollBar, QWidget

from ...commands.timeline_cmds import DeleteClips, SplitClips
from ...controllers.playback import PlaybackController
from ...controllers.project_controller import ProjectController
from .canvas import TimelineCanvas
from .ruler import Ruler
from .track_header import HeaderColumn
from .view_state import ViewState


class TimelinePanel(QWidget):
    def __init__(self, controller: ProjectController, playback: PlaybackController) -> None:
        super().__init__()
        self.controller, self.playback = controller, playback
        self.view = ViewState()
        self.ruler = Ruler(self.view)
        self.canvas = TimelineCanvas(controller, self.view)
        self.canvas.snapping = controller.settings.snapping
        self.headers = HeaderColumn(controller, self.view)
        self.h_bar = QScrollBar(Qt.Orientation.Horizontal)
        self.v_bar = QScrollBar(Qt.Orientation.Vertical)
        grid = QGridLayout(self)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setSpacing(1)
        grid.addWidget(self.ruler, 0, 1)
        grid.addWidget(self.headers, 1, 0)
        grid.addWidget(self.canvas, 1, 1)
        grid.addWidget(self.v_bar, 1, 2)
        grid.addWidget(self.h_bar, 2, 1)
        grid.setColumnStretch(1, 1)
        grid.setRowStretch(1, 1)

        self.h_bar.valueChanged.connect(lambda v: self.view.set_scroll(x=v))
        self.v_bar.valueChanged.connect(lambda v: self.view.set_scroll(y=v))
        self.view.changed.connect(self._sync_bars)
        self.ruler.seek_requested.connect(playback.seek)
        self.canvas.seek_requested.connect(playback.seek)
        self.canvas.zoom_requested.connect(lambda f, x: self.view.set_zoom(self.view.zoom * f, x))
        self.canvas.scroll_requested.connect(self._scroll_by)
        playback.position_changed.connect(self._playhead_moved)
        controller.project_opened.connect(self._opened)
        controller.changed.connect(self._changed)
        controller.selection_changed.connect(self.canvas.update)
        controller.media_changed.connect(self.canvas.update)

    def _opened(self) -> None:
        self.view.heights = {}
        self.view.scroll_x = self.view.scroll_y = 0
        self._changed()
        self.zoom_to_fit()

    def _changed(self) -> None:
        self.view.tracks = self.controller.project.sequence.tracks
        self.ruler.fps = self.controller.project.settings.fps
        self.view.changed.emit()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._sync_bars()

    def _sync_bars(self) -> None:
        project = self.controller.project
        if project is None:
            return
        width, height = self.canvas.width(), self.canvas.height()
        # Leave half a screen of empty space after the last clip.
        extent = int(max(project.sequence.duration, self.playback.position) * self.view.zoom)
        for bar, page, limit, value in (
            (self.h_bar, width, max(extent - width // 2, self.view.scroll_x), self.view.scroll_x),
            (self.v_bar, height, max(0, self.view.content_height() - height), self.view.scroll_y),
        ):
            bar.blockSignals(True)
            bar.setPageStep(page)
            bar.setSingleStep(40)
            bar.setRange(0, max(0, limit))
            bar.setValue(value)
            bar.blockSignals(False)
        if self.view.scroll_y > self.v_bar.maximum():
            self.view.set_scroll(y=self.v_bar.maximum())

    def _scroll_by(self, dx: int, dy: int) -> None:
        y = min(self.view.scroll_y + dy, self.v_bar.maximum())
        self.view.set_scroll(self.view.scroll_x + dx, y)

    def _playhead_moved(self, frame: int) -> None:
        self.canvas.playhead = self.ruler.playhead = frame
        x = self.view.x_of(frame)
        if not 0 <= x <= self.canvas.width():  # turn the page to keep the playhead visible
            self.view.set_scroll(x=frame * self.view.zoom - self.canvas.width() * 0.1)
        self.canvas.update()
        self.ruler.update()

    # --- actions ---------------------------------------------------------

    def zoom_by(self, factor: float) -> None:
        x = self.view.x_of(self.playback.position)
        anchor = x if 0 <= x <= self.canvas.width() else self.canvas.width() / 2
        self.view.set_zoom(self.view.zoom * factor, anchor)

    def zoom_to_fit(self) -> None:
        frames = self.controller.project.sequence.duration
        if not frames:  # show about 30 seconds of an empty timeline
            frames = int(30 * self.controller.project.settings.fps)
        self.view.scroll_x = 0
        self.view.set_zoom(max(1, self.canvas.width() - 30) / frames)

    def set_snapping(self, on: bool) -> None:
        self.canvas.snapping = on
        self.controller.settings.snapping = on
        self.controller.settings.save()
        self.controller.message.emit(f"Snapping {'on' if on else 'off'}")

    def split(self) -> None:
        at = self.playback.position
        ids = self.controller.selection or {
            c.id
            for t, c in self.controller.project.sequence.all_clips()
            if not t.locked and c.start < at < c.end
        }
        self.controller.execute(SplitClips(ids, at))

    def delete(self, ripple: bool = False) -> None:
        self.controller.execute(DeleteClips(self.controller.selection, ripple))

    def select_all(self) -> None:
        clips = self.controller.project.sequence.all_clips()
        self.controller.select({c.id for t, c in clips if not t.locked})

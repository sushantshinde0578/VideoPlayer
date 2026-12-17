"""Zoom, scroll and row geometry shared by the timeline's widgets."""

from __future__ import annotations

from PySide6.QtCore import QObject, Signal

MIN_HEIGHT, DEFAULT_HEIGHT, MAX_HEIGHT = 32, 58, 200
MIN_ZOOM, MAX_ZOOM = 0.005, 40.0  # pixels per frame
ROW_GAP = 2


class ViewState(QObject):
    changed = Signal()

    def __init__(self) -> None:
        super().__init__()
        self.zoom = 4.0
        self.scroll_x = 0
        self.scroll_y = 0
        self.heights: dict[str, int] = {}  # track id -> pixels
        self.tracks: tuple = ()

    def x_of(self, frame: float) -> float:
        return frame * self.zoom - self.scroll_x

    def frame_at(self, x: float) -> int:
        return max(0, round((x + self.scroll_x) / self.zoom))

    def height_of(self, track_id: str) -> int:
        return self.heights.get(track_id, DEFAULT_HEIGHT)

    def set_height(self, track_id: str, height: int) -> None:
        self.heights[track_id] = min(MAX_HEIGHT, max(MIN_HEIGHT, height))
        self.changed.emit()

    def rows(self):
        """Yields (track, top, height) in widget coordinates."""
        y = -self.scroll_y
        for track in self.tracks:
            height = self.height_of(track.id)
            yield track, y, height
            y += height + ROW_GAP

    def track_at(self, y: float):
        return next((t for t, top, h in self.rows() if top <= y < top + h), None)

    def content_height(self) -> int:
        return sum(self.height_of(t.id) + ROW_GAP for t in self.tracks)

    def set_scroll(self, x: int | None = None, y: int | None = None) -> None:
        self.scroll_x = self.scroll_x if x is None else max(0, int(x))
        self.scroll_y = self.scroll_y if y is None else max(0, int(y))
        self.changed.emit()

    def set_zoom(self, zoom: float, anchor_x: float = 0) -> None:
        """Keeps the frame under `anchor_x` in place."""
        frame = (anchor_x + self.scroll_x) / self.zoom
        self.zoom = min(MAX_ZOOM, max(MIN_ZOOM, zoom))
        self.scroll_x = max(0, round(frame * self.zoom - anchor_x))
        self.changed.emit()

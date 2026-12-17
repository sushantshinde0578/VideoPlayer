"""Track name and controls to the left of the timeline."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QPainter
from PySide6.QtWidgets import (
    QHBoxLayout, QInputDialog, QLabel, QMenu, QSlider, QToolButton, QVBoxLayout, QWidget,
)  # fmt: skip

from ...commands.property_cmds import SetTrackProperties
from ...commands.timeline_cmds import RemoveTrack
from ...controllers.project_controller import ProjectController
from ...domain.model import Track
from .. import theme
from .view_state import ViewState

WIDTH = 190
RESIZE_GRIP = 5


class TrackHeader(QWidget):
    def __init__(self, controller: ProjectController, view: ViewState, track: Track) -> None:
        super().__init__()
        self.controller, self.view = controller, view
        self.track = track
        self._resize_from: tuple[float, int] | None = None
        self._gesture = 0
        self.setMouseTracking(True)
        self.setToolTip("Double-click to rename. Drag the lower edge to change the height.")
        self.name = QLabel()
        self.mute = self._button("Mute this track", lambda: self._set(muted=not self.track.muted))
        self.lock = self._button("Lock this track", lambda: self._set(locked=not self.track.locked))
        self.eye = self._button("Hide this track", lambda: self._set(visible=not self.track.visible))
        self.volume = QSlider(Qt.Orientation.Horizontal, minimum=0, maximum=200)
        self.volume.setAccessibleName("Track volume")
        self.volume.sliderPressed.connect(self._new_gesture)
        self.volume.valueChanged.connect(self._volume_moved)
        top = QHBoxLayout()
        top.setSpacing(0)
        top.addWidget(self.name, 1)
        for button in (self.eye, self.mute, self.lock):
            top.addWidget(button)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 2, 4, 6)
        layout.setSpacing(0)
        layout.addLayout(top)
        layout.addWidget(self.volume)
        layout.addStretch()
        self.refresh(track)

    def _button(self, tip: str, action) -> QToolButton:
        button = QToolButton(toolTip=tip)
        button.setAccessibleName(tip)
        button.setFixedSize(26, 24)
        button.clicked.connect(action)
        return button

    def refresh(self, track: Track) -> None:
        self.track = track
        self.name.setText(track.name)
        self.mute.setVisible(track.kind != "text")
        self.eye.setVisible(track.kind != "audio")
        self.mute.setIcon(theme.icon("mute" if track.muted else "volume", "danger" if track.muted else "muted"))
        self.mute.setToolTip("Unmute this track" if track.muted else "Mute this track")
        self.lock.setIcon(theme.icon("lock" if track.locked else "unlock", "accent" if track.locked else "muted"))
        self.lock.setToolTip("Unlock this track" if track.locked else "Lock this track")
        self.eye.setIcon(theme.icon("visible" if track.visible else "hidden", "muted" if track.visible else "danger"))
        self.eye.setToolTip("Hide this track" if track.visible else "Show this track")
        self.volume.setVisible(track.kind != "text" and self.view.height_of(track.id) >= 48)
        self.volume.blockSignals(True)
        self.volume.setValue(round(track.volume * 100))
        self.volume.blockSignals(False)
        self.volume.setToolTip(f"Track volume: {track.volume:.0%}")

    def _set(self, **changes) -> None:
        self.controller.execute(SetTrackProperties(self.track.id, **changes))

    def _new_gesture(self) -> None:
        self._gesture += 1

    def _volume_moved(self, value: int) -> None:
        if not self.volume.isSliderDown():
            self._new_gesture()
        gesture = ("track-volume", self._gesture)
        self.controller.execute(SetTrackProperties(self.track.id, gesture, volume=value / 100))

    def rename(self) -> None:
        name, ok = QInputDialog.getText(self, "Rename track", "Track name:", text=self.track.name)
        if ok:
            self._set(name=name.strip())

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.fillRect(self.rect(), theme.color("panel"))
        stripe = {"video": "video", "audio": "audio", "text": "text_clip"}[self.track.kind]
        painter.fillRect(0, 0, 3, self.height(), theme.color(stripe))

    def contextMenuEvent(self, event) -> None:
        menu = QMenu(self)
        menu.addAction("Rename…", self.rename)
        menu.addAction(
            "Delete track", lambda: self.controller.execute(RemoveTrack(self.track.id))
        ).setEnabled(not self.track.clips and not self.track.locked)
        menu.exec(event.globalPos())

    def mouseDoubleClickEvent(self, event) -> None:
        self.rename()

    def _on_grip(self, event) -> bool:
        return event.position().y() >= self.height() - RESIZE_GRIP

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self._on_grip(event):
            self._resize_from = (event.globalPosition().y(), self.height())

    def mouseMoveEvent(self, event) -> None:
        if self._resize_from:
            start_y, start_height = self._resize_from
            change = event.globalPosition().y() - start_y
            self.view.set_height(self.track.id, round(start_height + change))
        else:
            self.setCursor(
                Qt.CursorShape.SizeVerCursor if self._on_grip(event) else Qt.CursorShape.ArrowCursor
            )

    def mouseReleaseEvent(self, event) -> None:
        self._resize_from = None


class HeaderColumn(QWidget):
    """Keeps one header per track aligned with the canvas rows."""

    def __init__(self, controller: ProjectController, view: ViewState) -> None:
        super().__init__()
        self.controller, self.view = controller, view
        self.headers: dict[str, TrackHeader] = {}
        self.setFixedWidth(WIDTH)
        view.changed.connect(self.sync)

    def sync(self) -> None:
        wanted = {t.id for t in self.view.tracks}
        for track_id in set(self.headers) - wanted:
            self.headers.pop(track_id).deleteLater()
        for track, top, height in self.view.rows():
            header = self.headers.get(track.id)
            if header is None:
                header = self.headers[track.id] = TrackHeader(self.controller, self.view, track)
                header.setParent(self)
                header.show()
            header.refresh(track)
            header.setGeometry(0, top, WIDTH, height)

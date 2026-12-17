"""Playhead, transport and the preview rendering thread."""

from __future__ import annotations

import logging
import threading
import time
from collections import deque

from PySide6.QtCore import QObject, QTimer, Signal
from PySide6.QtGui import QImage

from ..domain.model import Project
from ..domain.plan import audio_pieces
from ..domain.time import nominal_rate
from ..services.audio_engine import AudioEngine
from ..services.compositor import Compositor
from ..services.ffmpeg_runner import FFmpegError
from ..services.frame_cache import FrameCache, FrameProvider

log = logging.getLogger(__name__)
AHEAD = 10  # composited frames buffered during playback
SHUTTLE_SPEEDS = (1, 2, 4, 8)


class PreviewRenderer(QObject):
    """Background thread that composites frames: latest request wins while paused,
    and frames are buffered ahead while playing."""

    still_ready = Signal(int, QImage)

    def __init__(self, cache: FrameCache) -> None:
        super().__init__()
        self._cache = cache
        self._wake = threading.Condition()
        self._project: Project | None = None
        self._size = (2, 2)
        self._still: int | None = None
        self._play: tuple[int, int] | None = None  # next frame, step
        self._generation = 0
        self._stop = False
        self.clock = 0  # frame currently due, updated by the UI thread
        self.buffer: deque[tuple[int, QImage]] = deque()
        self._thread = threading.Thread(target=self._loop, name="preview", daemon=True)
        self._thread.start()

    def show(self, project: Project, frame: int, size: tuple[int, int]) -> None:
        with self._wake:
            self._project, self._still, self._size = project, frame, size
            self._play = None
            self._restart()

    def play(self, project: Project, frame: int, step: int, size: tuple[int, int]) -> None:
        with self._wake:
            self._project, self._play, self._size = project, (frame, step), size
            self._still = None
            self.clock = frame
            self._restart()

    def halt(self) -> None:
        with self._wake:
            self._still = self._play = None
            self._restart()

    def _restart(self) -> None:
        self._generation += 1
        self.buffer.clear()
        self._wake.notify()

    def notify_space(self) -> None:
        with self._wake:
            self._wake.notify()

    def close(self) -> None:
        with self._wake:
            self._stop = True
            self._wake.notify()
        self._thread.join(timeout=5)

    def _next_job(self):
        """Returns (project, frame, size, step or None, generation); blocks until there is one."""
        with self._wake:
            while not self._stop:
                if self._still is not None:
                    frame, self._still = self._still, None
                    return self._project, frame, self._size, None, self._generation
                if self._play is not None and len(self.buffer) < AHEAD:
                    frame, step = self._play
                    if (self.clock - frame) * step > 0:  # fell behind: drop frames to catch up
                        frame = self.clock + step
                    if 0 <= frame < self._project.sequence.duration:
                        self._play = (frame + step, step)
                        return self._project, frame, self._size, step, self._generation
                self._wake.wait()
        return None

    def _loop(self) -> None:
        compositor = Compositor(FrameProvider(self._cache))
        while (job := self._next_job()) is not None:
            project, frame, size, step, generation = job
            compositor.reverse = step is not None and step < 0
            try:
                image = compositor.render(project, frame, size)
                if step is not None and step > 0 and frame % 10 < step:
                    second = nominal_rate(project.settings.fps)
                    compositor.prepare(project, frame + 1, frame + 1 + second * step, size)
            except Exception:
                log.exception("Preview frame %s failed", frame)
                image = QImage(*size, QImage.Format.Format_RGB32)
                image.fill(0)
            with self._wake:
                if generation != self._generation:
                    continue
                if step is not None:
                    self.buffer.append((frame, image))
                    continue
            self.still_ready.emit(frame, image)
            try:
                compositor.provider.warm_up()
            except FFmpegError as e:
                log.warning("%s", e)
        compositor.provider.close()


class PlaybackController(QObject):
    frame_ready = Signal(QImage)
    position_changed = Signal(int)
    state_changed = Signal()

    def __init__(self, cache_mb: int, quality: float) -> None:
        super().__init__()
        self.cache = FrameCache(cache_mb)
        self.renderer = PreviewRenderer(self.cache)
        self.renderer.still_ready.connect(self._show_still)
        self.quality = quality
        self.project: Project | None = None
        self.position = 0
        self.speed = 0  # 0 = paused, negative = reverse
        self.loop = False
        self.dropped = 0
        self._engine: AudioEngine | None = None
        self._origin = 0
        self._started: float | None = None  # None while the first frame is prepared
        self._timer = QTimer(self)
        self._timer.setInterval(16)
        self._timer.timeout.connect(self._tick)

    @property
    def playing(self) -> bool:
        return self.speed != 0

    @property
    def last_frame(self) -> int:
        return max(0, self.project.sequence.duration - 1) if self.project else 0

    def set_project(self, project: Project | None) -> None:
        """Call after every edit; the snapshot keeps the render thread isolated from later ones."""
        was_playing = self.speed
        self._halt()
        self.project = project.snapshot() if project else None
        if self.project is None:
            self.renderer.halt()
            self.cache.clear()
            self.position = 0
            return
        if was_playing and self.project.sequence.duration:
            self.play(was_playing)
        else:
            self.refresh()
            self.state_changed.emit()

    def set_quality(self, quality: float) -> None:
        self.quality = quality
        self.set_project(self.project)

    def frame_size(self) -> tuple[int, int]:
        s = self.project.settings
        return max(2, round(s.width * self.quality)), max(2, round(s.height * self.quality))

    def refresh(self) -> None:
        if self.project:
            self.renderer.show(self.project, self.position, self.frame_size())

    def _show_still(self, frame: int, image: QImage) -> None:
        if not self.playing:
            self.frame_ready.emit(image)

    # --- transport -------------------------------------------------------

    def seek(self, frame: int) -> None:
        """Positions past the end are allowed, so clips can be placed there."""
        speed = self.speed
        self._halt()
        self._move(max(0, frame))
        if speed and self.position <= self.last_frame:
            self.play(speed)
        else:
            self.refresh()
            if speed:
                self.state_changed.emit()

    def step(self, frames: int) -> None:
        self.pause()
        self.seek(self.position + frames)

    def toggle(self) -> None:
        if self.playing:
            self.pause()
        else:
            self.play(1)

    def pause(self) -> None:
        if self.playing:
            self._halt()
            self.refresh()
            self.state_changed.emit()

    def stop(self) -> None:
        """Pause and return to the beginning."""
        self._halt()
        self._move(0)
        self.refresh()
        self.state_changed.emit()

    def shuttle(self, direction: int) -> None:
        """J and L: each press in the same direction goes faster."""
        current = abs(self.speed) if self.speed * direction > 0 else 0
        faster = next((s for s in SHUTTLE_SPEEDS if s > current), SHUTTLE_SPEEDS[-1])
        self._halt()
        self.play(faster * direction)

    def play(self, speed: int) -> None:
        if not self.project or not self.project.sequence.duration:
            return
        if speed > 0 and self.position >= self.last_frame:
            self._move(0)
        if speed < 0 and self.position > self.last_frame:
            self._move(self.last_frame)
        self.speed = speed
        self.dropped = 0
        self._origin, self._started = self.position, None
        if speed == 1 and audio_pieces(self.project):  # shuttling is silent
            self._engine = AudioEngine(self.project, self.position)
        self.renderer.play(self.project, self.position, speed, self.frame_size())
        self._waiting_since = time.perf_counter()
        self._timer.start()
        self.state_changed.emit()

    def _halt(self) -> None:
        self._timer.stop()
        self.speed = 0
        self.renderer.halt()
        self._drop_engine()

    def _drop_engine(self) -> None:
        if self._engine:
            self._engine.close()
            self._engine = None

    def _move(self, frame: int) -> None:
        if frame != self.position:
            self.position = frame
            self.position_changed.emit(frame)

    def _tick(self) -> None:
        buffer = self.renderer.buffer
        if self._started is None:
            # Start the clock once picture and sound are both ready.
            audio_ready = self._engine is None or self._engine.ready.is_set()
            timed_out = time.perf_counter() - self._waiting_since > 3
            if not (buffer and audio_ready) and not timed_out:
                return
            if self._engine:
                self._engine.start()
                if self._engine.failed:  # no sound device: play by the system clock
                    self._drop_engine()
            self._started = time.perf_counter()
        if self._engine and self._engine.lost:
            log.warning("The sound device disappeared during playback")
            self.pause()
            return
        if self._engine:
            elapsed = self._engine.position()
        else:
            elapsed = (time.perf_counter() - self._started) * self.speed
        due = self._origin + int(elapsed * self.project.settings.fps)
        self.renderer.clock = due
        image, shown = None, None
        direction = 1 if self.speed > 0 else -1
        while buffer and (buffer[0][0] - due) * direction <= 0:
            if image is not None:
                self.dropped += abs(self.speed) == 1
            shown, image = buffer.popleft()
        self.renderer.notify_space()
        if image is not None:
            self.frame_ready.emit(image)
        self._move(min(max(0, due), self.last_frame))
        if due > self.last_frame or due < 0:
            speed = self.speed
            self._halt()
            if self.loop and speed > 0:
                self._move(0)
                self.play(speed)
            else:
                self.refresh()
                self.state_changed.emit()

    def close(self) -> None:
        self._halt()
        self.renderer.close()

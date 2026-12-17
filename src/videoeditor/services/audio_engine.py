"""Mixes timeline audio and plays it. Playback position is the master clock (PRD 6.5)."""

from __future__ import annotations

import logging
import subprocess
import threading
from collections import deque
from fractions import Fraction

import numpy as np

from ..domain.model import Asset, Project
from ..domain.plan import AudioPiece, audio_pieces
from . import ffmpeg_runner
from .media_graph import sec

log = logging.getLogger(__name__)
CHANNELS = 2
BLOCK = 1024
BUFFER_BLOCKS = 24  # about half a second


def envelope(piece: AudioPiece, offset: int, count: int, per_frame: Fraction) -> np.ndarray | None:
    """Fade gain for `count` samples from `offset` samples into the piece; None if flat."""
    gain = None
    for kind, start, length in piece.fades:
        first, span = float(start * per_frame), float(length * per_frame)
        if (kind == "in" and offset >= first + span) or (kind == "out" and offset + count <= first):
            continue
        ramp = np.clip((np.arange(offset, offset + count) - first) / span, 0, 1)
        ramp = ramp if kind == "in" else 1 - ramp
        gain = ramp if gain is None else gain * ramp
    return None if gain is None else gain.astype(np.float32)[:, None]


class _PieceReader:
    """Streams one piece's samples from FFmpeg."""

    def __init__(self, asset: Asset, piece: AudioPiece, skip: int, rate: int, fps: Fraction) -> None:
        start = Fraction(piece.source_in) / fps + Fraction(skip, rate)
        self._proc = ffmpeg_runner.spawn(
            "ffmpeg",
            ["-v", "error", "-ss", sec(start), "-i", asset.path, "-map", "0:a:0", "-vn",
             "-af", "aresample=async=1:first_pts=0",
             "-ac", str(CHANNELS), "-ar", str(rate), "-f", "f32le", "pipe:1"],
            stdout=subprocess.PIPE,
        )  # fmt: skip

    def read(self, count: int) -> np.ndarray:
        data = self._proc.stdout.read(count * CHANNELS * 4)
        usable = len(data) // (CHANNELS * 4) * CHANNELS * 4
        samples = np.frombuffer(data[:usable], np.float32).reshape(-1, CHANNELS)
        if len(samples) < count:
            samples = np.pad(samples, ((0, count - len(samples)), (0, 0)))
        return samples

    def close(self) -> None:
        self._proc.kill()
        self._proc.wait()
        self._proc.stdout.close()


class AudioMixer:
    """Produces the mixed timeline sequentially from a start frame."""

    def __init__(self, project: Project, start_frame: int) -> None:
        self.project = project
        self.rate = project.settings.sample_rate
        self.per_frame = Fraction(self.rate) / project.settings.fps
        self.position = int(start_frame * self.per_frame)
        self.pieces = [p for p in audio_pieces(project) if p.end > start_frame]
        self._readers: dict[AudioPiece, _PieceReader] = {}
        self._failed: set[AudioPiece] = set()

    def read(self, count: int) -> np.ndarray:
        out = np.zeros((count, CHANNELS), np.float32)
        begin, end = self.position, self.position + count
        for piece in self.pieces:
            first, last = int(piece.start * self.per_frame), int(piece.end * self.per_frame)
            if first - self.rate // 2 > end or last <= begin:
                if reader := self._readers.pop(piece, None):
                    reader.close()
                continue
            reader = self._reader(piece, max(0, begin - first))
            lo, hi = max(begin, first), min(end, last)
            if reader is None or hi <= lo:
                continue
            samples = reader.read(hi - lo) * piece.gain
            gain = envelope(piece, lo - first, hi - lo, self.per_frame)
            out[lo - begin : hi - begin] += samples if gain is None else samples * gain
        self.position = end
        return np.clip(out, -1, 1, out=out)

    def _reader(self, piece: AudioPiece, skip: int) -> _PieceReader | None:
        if piece not in self._readers and piece not in self._failed:
            asset = self.project.assets[piece.asset_id]
            try:
                self._readers[piece] = _PieceReader(
                    asset, piece, skip, self.rate, self.project.settings.fps
                )
            except ffmpeg_runner.FFmpegError as e:
                log.error("Audio preview failed for %s: %s", asset.path, e)
                self._failed.add(piece)
        return self._readers.get(piece)

    def close(self) -> None:
        for reader in self._readers.values():
            reader.close()
        self._readers.clear()


class AudioEngine:
    """Plays a project from a frame. `position()` gives seconds actually heard."""

    def __init__(self, project: Project, start_frame: int) -> None:
        import sounddevice

        self.rate = project.settings.sample_rate
        self._mixer = AudioMixer(project, start_frame)
        self._blocks: deque[np.ndarray] = deque()
        self._space = threading.Condition()
        self._stopping = False
        self.ready = threading.Event()
        self._played = 0  # samples handed to the device
        self._mark = (0, 0.0)  # (samples, device time when they are heard)
        self._stream = sounddevice.OutputStream(
            samplerate=self.rate, channels=CHANNELS, blocksize=BLOCK, dtype="float32",
            callback=self._callback,
        )  # fmt: skip
        self._thread = threading.Thread(target=self._fill, name="audio-mixer", daemon=True)
        self._thread.start()

    def start(self) -> None:
        self._stream.start()

    def _fill(self) -> None:
        try:
            while True:
                with self._space:
                    while not self._stopping and len(self._blocks) >= BUFFER_BLOCKS:
                        self._space.wait(0.1)  # the callback may skip a notify
                    if self._stopping:
                        return
                self._blocks.append(self._mixer.read(BLOCK))
                if len(self._blocks) >= 4:
                    self.ready.set()
        except Exception:
            log.exception("Audio mixing stopped")
        finally:
            self.ready.set()
            self._mixer.close()

    def _callback(self, out, frames, time, status) -> None:
        try:
            block = self._blocks.popleft()
        except IndexError:  # underrun: play silence without advancing the clock
            out.fill(0)
            return
        out[:] = block
        self._mark = (self._played, time.outputBufferDacTime)
        self._played += frames
        if self._space.acquire(blocking=False):
            self._space.notify()
            self._space.release()

    def position(self) -> float:
        samples, heard_at = self._mark
        if not self._played:
            return 0.0
        elapsed = self._stream.time - heard_at
        return max(0.0, min(samples / self.rate + elapsed, self._played / self.rate))

    def close(self) -> None:
        with self._space:
            self._stopping = True
            self._space.notify()
        self._stream.close()
        self._thread.join(timeout=3)

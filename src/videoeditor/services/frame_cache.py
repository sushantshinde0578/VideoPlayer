"""Decodes source frames through FFmpeg pipes and keeps recent ones in memory."""

from __future__ import annotations

import logging
import subprocess
import threading
from collections import OrderedDict
from fractions import Fraction

from ..domain.model import Asset
from . import ffmpeg_runner
from .media_graph import color_matrix, video_read

log = logging.getLogger(__name__)

# Reading this far ahead on an open stream is cheaper than starting a new one.
MAX_SKIP = 45
MAX_STREAMS = 6
REVERSE_BLOCK = 24


class FrameCache:
    """Thread-safe LRU cache with a byte budget."""

    def __init__(self, budget_mb: int = 512) -> None:
        self._items: OrderedDict[tuple, bytes] = OrderedDict()
        self._lock = threading.Lock()
        self._bytes = 0
        self.set_budget(budget_mb)

    def set_budget(self, megabytes: int) -> None:
        with self._lock:
            self._budget = megabytes * 1024 * 1024
            self._evict()

    def get(self, key: tuple) -> bytes | None:
        with self._lock:
            data = self._items.get(key)
            if data is not None:
                self._items.move_to_end(key)
            return data

    def put(self, key: tuple, data: bytes) -> None:
        with self._lock:
            old = self._items.pop(key, None)
            self._bytes += len(data) - (len(old) if old else 0)
            self._items[key] = data
            self._evict()

    def _evict(self) -> None:
        while self._bytes > self._budget and self._items:
            _, data = self._items.popitem(last=False)
            self._bytes -= len(data)

    def clear(self) -> None:
        with self._lock:
            self._items.clear()
            self._bytes = 0

    @property
    def size_bytes(self) -> int:
        return self._bytes


class FrameStream:
    """One FFmpeg process producing consecutive BGRA frames of an asset."""

    def __init__(self, asset: Asset, first: int, fps: Fraction, size: tuple[int, int]) -> None:
        self.key = (asset.id, asset.path, asset.file_mtime, fps, size)
        self.position = first
        self.failed = False
        self._bytes = size[0] * size[1] * 4
        read = video_read(asset, first, fps)
        scale = f"scale={size[0]}:{size[1]}:flags=bilinear:in_color_matrix={color_matrix(asset)}"
        self._proc = ffmpeg_runner.spawn(
            "ffmpeg",
            ["-v", "error", *read.input_args, "-map", "0:v:0", "-an", "-sn", "-dn",
             "-vf", f"{read.filters},{scale}", "-fps_mode", "passthrough",
             "-f", "rawvideo", "-pix_fmt", "bgra", "pipe:1"],
            stdout=subprocess.PIPE,
            bufsize=0,
        )  # fmt: skip

    def read(self) -> bytes | None:
        """Next frame, or None at the end of the media."""
        data = bytearray(self._bytes)
        view, got = memoryview(data), 0
        while got < self._bytes:
            n = self._proc.stdout.readinto(view[got:])
            if not n:
                return None
            got += n
        self.position += 1
        return bytes(data)

    def close(self) -> None:
        self._proc.kill()
        self._proc.wait()
        self._proc.stdout.close()


class FrameProvider:
    """Random access to source frames. Used from a single worker thread."""

    def __init__(self, cache: FrameCache) -> None:
        self.cache = cache
        self._streams: list[FrameStream] = []  # least recently used first

    def get(
        self, asset: Asset, frame: int, fps: Fraction, size: tuple[int, int], reverse: bool = False
    ) -> bytes | None:
        """BGRA pixels of a source frame. Past the end, the last frame is held."""
        base = (asset.id, asset.path, asset.file_mtime, fps, size)
        frame = min(max(0, frame), asset.length_frames(fps) - 1)
        cached = self.cache.get((*base, frame))
        if cached is not None:
            return cached
        first = max(0, frame - REVERSE_BLOCK + 1) if reverse else frame
        stream = self._stream_for(asset, first, fps, size)
        last = None
        while stream.position <= frame:
            position = stream.position
            data = stream.read()
            if data is None:  # media shorter than its header claims
                self._drop(stream)
                if last is None:
                    last = self._last_before(base, position)
                if last is not None:
                    self.cache.put((*base, frame), last)
                return last
            last = data
            self.cache.put((*base, position), data)
        return last

    def prepare(self, asset: Asset, frame: int, fps: Fraction, size: tuple[int, int]) -> None:
        """Start decoding early so playback does not stall at a cut."""
        key = (asset.id, asset.path, asset.file_mtime, fps, size)
        if self.cache.get((*key, frame)) is None and self._find(key, frame) is None:
            self._open(asset, frame, fps, size)

    def _last_before(self, base: tuple, position: int) -> bytes | None:
        for earlier in range(position - 1, max(-1, position - 60), -1):
            if (data := self.cache.get((*base, earlier))) is not None:
                return data
        return None

    def _find(self, key: tuple, frame: int) -> FrameStream | None:
        usable = [s for s in self._streams if s.key == key and 0 <= frame - s.position <= MAX_SKIP]
        return max(usable, key=lambda s: s.position, default=None)

    def _stream_for(self, asset, frame, fps, size) -> FrameStream:
        key = (asset.id, asset.path, asset.file_mtime, fps, size)
        stream = self._find(key, frame)
        if stream is None:
            return self._open(asset, frame, fps, size)
        self._streams.remove(stream)
        self._streams.append(stream)
        return stream

    def _open(self, asset, frame, fps, size) -> FrameStream:
        while len(self._streams) >= MAX_STREAMS:
            self._drop(self._streams[0])
        stream = FrameStream(asset, frame, fps, size)
        self._streams.append(stream)
        return stream

    def _drop(self, stream: FrameStream) -> None:
        self._streams.remove(stream)
        stream.close()

    def close(self) -> None:
        for stream in list(self._streams):
            self._drop(stream)

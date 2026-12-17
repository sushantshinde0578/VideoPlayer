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
MAX_WARM = 3


def stream_key(asset: Asset, fps: Fraction, size: tuple[int, int]) -> tuple:
    return (asset.id, asset.path, asset.file_mtime, fps, size)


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
    """One FFmpeg process producing consecutive BGRA frames of an asset.

    Starting the process is the slow part of a seek, so it can be created ahead of
    time: it waits for its start position on stdin until `start` is called.
    """

    def __init__(self, asset: Asset, fps: Fraction, size: tuple[int, int]) -> None:
        self.key = stream_key(asset, fps, size)
        self.position = 0
        self._asset, self._fps = asset, fps
        self._bytes = size[0] * size[1] * 4
        scale = f"scale={size[0]}:{size[1]}:flags=bilinear:in_color_matrix={color_matrix(asset)}"
        self._proc = ffmpeg_runner.spawn(
            "ffmpeg",
            ["-v", "error", "-nostdin", "-/ss", "pipe:0", "-i", asset.path,
             "-map", "0:v:0", "-an", "-sn", "-dn",
             "-vf", f"{video_read(asset, 0, fps).filters},{scale}", "-fps_mode", "passthrough",
             "-f", "rawvideo", "-pix_fmt", "bgra", "pipe:1"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            bufsize=0,
        )  # fmt: skip

    def start(self, first: int) -> FrameStream:
        read = video_read(self._asset, first, self._fps)
        self.position = first
        self._skip = read.skip
        try:
            self._proc.stdin.write(read.input_args[1].encode())
            self._proc.stdin.close()
        except OSError:  # the process has died; read() will report the end of the media
            log.warning("FFmpeg stopped before it was used: %s", self._asset.path)
        return self

    def read(self) -> bytes | None:
        """Next frame, or None at the end of the media."""
        while self._skip:
            self._skip -= 1
            if self._read_frame() is None:
                return None
        data = self._read_frame()
        if data is not None:
            self.position += 1
        return data

    def _read_frame(self) -> bytes | None:
        data = bytearray(self._bytes)
        view, got = memoryview(data), 0
        while got < self._bytes:
            n = self._proc.stdout.readinto(view[got:])
            if not n:
                return None
            got += n
        return bytes(data)

    def close(self) -> None:
        self._proc.kill()
        self._proc.wait()
        self._proc.stdout.close()
        try:
            self._proc.stdin.close()
        except OSError:
            pass


class FrameProvider:
    """Random access to source frames. Used from a single worker thread."""

    def __init__(self, cache: FrameCache) -> None:
        self.cache = cache
        self._streams: list[FrameStream] = []  # least recently used first
        self._warm: dict[tuple, FrameStream] = {}  # started, waiting for a position
        self._recent: OrderedDict[tuple, tuple] = OrderedDict()  # what to keep warm

    def get(
        self, asset: Asset, frame: int, fps: Fraction, size: tuple[int, int], reverse: bool = False
    ) -> bytes | None:
        """BGRA pixels of a source frame. Past the end, the last frame is held."""
        base = stream_key(asset, fps, size)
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
        key = stream_key(asset, fps, size)
        if self.cache.get((*key, frame)) is None and self._find(key, frame) is None:
            self._open(asset, frame, fps, size)

    def warm_up(self) -> None:
        """Have a process ready for the next seek in each recently used asset."""
        for key, source in self._recent.items():
            if key not in self._warm:
                self._warm[key] = FrameStream(*source)

    def _last_before(self, base: tuple, position: int) -> bytes | None:
        for earlier in range(position - 1, max(-1, position - 60), -1):
            if (data := self.cache.get((*base, earlier))) is not None:
                return data
        return None

    def _find(self, key: tuple, frame: int) -> FrameStream | None:
        usable = [s for s in self._streams if s.key == key and 0 <= frame - s.position <= MAX_SKIP]
        return max(usable, key=lambda s: s.position, default=None)

    def _stream_for(self, asset, frame, fps, size) -> FrameStream:
        key = stream_key(asset, fps, size)
        stream = self._find(key, frame)
        if stream is None:
            return self._open(asset, frame, fps, size)
        self._streams.remove(stream)
        self._streams.append(stream)
        return stream

    def _open(self, asset, frame, fps, size) -> FrameStream:
        while len(self._streams) >= MAX_STREAMS:
            self._drop(self._streams[0])
        key = stream_key(asset, fps, size)
        self._recent[key] = (asset, fps, size)
        self._recent.move_to_end(key)
        while len(self._recent) > MAX_WARM:
            old, _ = self._recent.popitem(last=False)
            if old in self._warm:
                self._warm.pop(old).close()
        stream = self._warm.pop(key, None) or FrameStream(asset, fps, size)
        self._streams.append(stream.start(frame))
        return stream

    def _drop(self, stream: FrameStream) -> None:
        self._streams.remove(stream)
        stream.close()

    def close(self) -> None:
        for stream in list(self._streams):
            self._drop(stream)
        for stream in self._warm.values():
            stream.close()
        self._warm.clear()

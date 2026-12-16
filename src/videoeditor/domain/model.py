"""Project model.

Every entity except Project is immutable, so commands can undo by restoring old
references and worker threads can read a Sequence without locking.

Units: clip times (start, duration, source_in, fades) are frames at the *project*
frame rate, whatever the source's own rate. Asset length is exact seconds.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from fractions import Fraction
from typing import Iterable, Iterator, Literal

from .effects import Keyframe, TextProps
from .time import whole_frames
from .transitions import Transition

SCHEMA_VERSION = 1
DEFAULT_STILL_SECONDS = 5

AssetKind = Literal["video", "audio", "image"]
TrackKind = Literal["video", "audio", "text"]


def new_id() -> str:
    return str(uuid.uuid4())


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@dataclass(frozen=True, slots=True)
class ProjectSettings:
    width: int = 1920
    height: int = 1080
    fps: Fraction = Fraction(30)
    sample_rate: int = 48000
    audio_channels: int = 2


@dataclass(frozen=True, slots=True)
class Asset:
    id: str
    path: str
    kind: AssetKind
    relative_hint: str = ""
    duration: Fraction | None = None  # seconds; None for images
    width: int | None = None  # as displayed, after rotation and pixel aspect
    height: int | None = None
    fps: Fraction | None = None
    has_audio: bool = False
    codec: str | None = None
    color_space: str | None = None  # YUV matrix as reported by ffprobe
    file_size: int = 0
    file_mtime: float = 0.0

    @property
    def name(self) -> str:
        return self.path.replace("\\", "/").rsplit("/", 1)[-1]

    def length_frames(self, fps: Fraction) -> int | None:
        """Length in project frames, or None when unlimited (images)."""
        if self.kind == "image" or self.duration is None:
            return None
        return whole_frames(self.duration, fps)


@dataclass(frozen=True, slots=True)
class Clip:
    id: str
    asset_id: str | None
    start: int
    duration: int
    source_in: int = 0
    speed: Fraction = Fraction(1)
    volume: float = 1.0
    opacity: float = 1.0
    position: tuple[float, float] = (0.0, 0.0)
    scale: float = 1.0
    rotation: float = 0.0
    crop: tuple[int, int, int, int] = (0, 0, 0, 0)
    fade_in: int = 0
    fade_out: int = 0
    text: TextProps | None = None
    keyframes: dict[str, tuple[Keyframe, ...]] = field(default_factory=dict)
    transition_in: Transition | None = None

    @property
    def end(self) -> int:
        return self.start + self.duration


@dataclass(frozen=True, slots=True)
class Track:
    id: str
    kind: TrackKind
    name: str
    muted: bool = False
    locked: bool = False
    visible: bool = True
    volume: float = 1.0
    clips: tuple[Clip, ...] = ()

    def with_clips(self, clips: Iterable[Clip]) -> "Track":
        return replace(self, clips=tuple(sorted(clips, key=lambda c: c.start)))

    def clip_before(self, clip: Clip) -> Clip | None:
        """The clip that ends exactly where `clip` starts."""
        return next((c for c in self.clips if c.end == clip.start and c.id != clip.id), None)


@dataclass(frozen=True, slots=True)
class Sequence:
    """Tracks are listed top to bottom; the first video/text track is front-most."""

    tracks: tuple[Track, ...] = ()

    @property
    def duration(self) -> int:
        return max((c.end for t in self.tracks for c in t.clips), default=0)

    def all_clips(self) -> Iterator[tuple[Track, Clip]]:
        for track in self.tracks:
            for clip in track.clips:
                yield track, clip

    def track(self, track_id: str) -> Track:
        for track in self.tracks:
            if track.id == track_id:
                return track
        raise KeyError(track_id)

    def find_clip(self, clip_id: str) -> tuple[Track, Clip] | None:
        return next(((t, c) for t, c in self.all_clips() if c.id == clip_id), None)

    def with_track(self, new: Track) -> "Sequence":
        return Sequence(tuple(new if t.id == new.id else t for t in self.tracks))


def default_tracks() -> tuple[Track, ...]:
    return (
        Track(new_id(), "text", "Text 1"),
        Track(new_id(), "video", "Video 1"),
        Track(new_id(), "audio", "Audio 1"),
    )


@dataclass(slots=True)
class Project:
    id: str
    name: str
    settings: ProjectSettings = ProjectSettings()
    assets: dict[str, Asset] = field(default_factory=dict)
    sequence: Sequence = Sequence()
    schema_version: int = SCHEMA_VERSION
    created_at: str = field(default_factory=now_iso)
    modified_at: str = field(default_factory=now_iso)

    @classmethod
    def new(cls, name: str, settings: ProjectSettings | None = None) -> "Project":
        return cls(new_id(), name, settings or ProjectSettings(), {}, Sequence(default_tracks()))

    def snapshot(self) -> "Project":
        """A copy that later commands cannot change; safe to hand to a worker."""
        return replace(self, assets=dict(self.assets))

    def clip_kind(self, clip: Clip) -> str:
        return "text" if clip.text is not None else self.assets[clip.asset_id].kind

    def clip_name(self, clip: Clip) -> str:
        if clip.text is not None:
            return clip.text.content.split("\n")[0] or "Text"
        return self.assets[clip.asset_id].name

    def clip_source_length(self, clip: Clip) -> int | None:
        if clip.text is not None:
            return None
        return self.assets[clip.asset_id].length_frames(self.settings.fps)

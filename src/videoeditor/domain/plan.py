"""Turns a sequence into drawing and mixing instructions.

Preview and export both consume this plan, so they agree on timing.
"""

from __future__ import annotations

from dataclasses import dataclass

from .model import Clip, Project, Track
from .transitions import Transition


@dataclass(frozen=True, slots=True)
class VisualSegment:
    """Timeline range [start, end) drawing one clip, or two during a transition."""

    start: int
    end: int
    clip: Clip
    outgoing: Clip | None = None
    transition: Transition | None = None


def track_segments(track: Track) -> list[VisualSegment]:
    segments = []
    previous = None
    for clip in track.clips:
        start = clip.start
        if clip.transition_in is not None and previous is not None:
            middle = start + clip.transition_in.duration
            segments.append(VisualSegment(start, middle, clip, previous, clip.transition_in))
            start = middle
        if start < clip.end:
            segments.append(VisualSegment(start, clip.end, clip))
        previous = clip
    return segments


def visual_segments(project: Project) -> list[VisualSegment]:
    """All visible segments in drawing order: back track first."""
    return [
        seg
        for track in reversed(project.sequence.tracks)
        if track.kind != "audio" and track.visible
        for seg in track_segments(track)
    ]


def fade_alpha(clip: Clip, offset: int) -> float:
    """Fade level at `offset` frames from the clip start (matches FFmpeg's fade)."""
    level = 1.0
    if clip.fade_in and offset < clip.fade_in:
        level *= max(0.0, offset / clip.fade_in)
    if clip.fade_out and offset > clip.duration - clip.fade_out:
        level *= max(0.0, (clip.duration - offset) / clip.fade_out)
    return level


@dataclass(frozen=True, slots=True)
class AudioPiece:
    asset_id: str
    start: int  # timeline frames
    duration: int  # frames, including any tail under the next transition
    source_in: int
    gain: float
    fades: tuple[tuple[str, int, int], ...]  # ("in"/"out", offset from start, length)

    @property
    def end(self) -> int:
        return self.start + self.duration


def audio_pieces(project: Project) -> list[AudioPiece]:
    pieces = []
    for track in project.sequence.tracks:
        if track.muted or track.kind == "text":
            continue
        for i, clip in enumerate(track.clips):
            asset = project.assets.get(clip.asset_id) if clip.asset_id else None
            gain = clip.volume * track.volume
            if asset is None or not asset.has_audio or gain <= 0:
                continue
            fades = []
            if clip.transition_in:
                fades.append(("in", 0, clip.transition_in.duration))
            if clip.fade_in:
                fades.append(("in", 0, clip.fade_in))
            if clip.fade_out:
                fades.append(("out", clip.duration - clip.fade_out, clip.fade_out))
            duration = clip.duration
            following = track.clips[i + 1] if i + 1 < len(track.clips) else None
            if following is not None and following.transition_in:
                blend = following.transition_in.duration
                spare = project.clip_source_length(clip) - clip.source_in - clip.duration
                if spare > 0:
                    fades.append(("out", clip.duration, blend))
                    duration += min(blend, spare)
            pieces.append(
                AudioPiece(asset.id, clip.start, duration, clip.source_in, gain, tuple(fades))
            )
    return pieces

"""Commands that edit clips and tracks."""

from __future__ import annotations

from dataclasses import replace
from typing import Iterable

from ..domain.model import Clip, Project, Sequence, Track, new_id
from ..domain.transitions import Transition
from ..domain.validation import ValidationError
from .base import EditCommand


def editable_track(project: Project, track_id: str) -> Track:
    try:
        track = project.sequence.track(track_id)
    except KeyError:
        raise ValidationError("That track no longer exists.") from None
    if track.locked:
        raise ValidationError(f"Track “{track.name}” is locked.")
    return track


def editable_clip(project: Project, clip_id: str) -> tuple[Track, Clip]:
    found = project.sequence.find_clip(clip_id)
    if found is None:
        raise ValidationError("That clip no longer exists.")
    editable_track(project, found[0].id)
    return found


def replace_clip(project: Project, track: Track, new: Clip) -> None:
    clips = [new if c.id == new.id else c for c in track.clips]
    project.sequence = project.sequence.with_track(track.with_clips(clips))


def open_gap(track: Track, at: int, length: int) -> Track:
    """Shift later clips right so [at, at+length) is free. Fails inside a clip."""
    if any(c.start < at < c.end for c in track.clips):
        raise ValidationError("There is already a clip at that position.")
    first = min((c.start for c in track.clips if c.start >= at), default=at + length)
    shift = max(0, at + length - first)
    return track.with_clips(
        replace(c, start=c.start + shift) if c.start >= at else c for c in track.clips
    )


class InsertClip(EditCommand):
    description = "Insert clip"

    def __init__(self, track_id: str, clip: Clip, ripple: bool = False) -> None:
        super().__init__()
        self.track_id, self.clip, self.ripple = track_id, clip, ripple

    def apply(self, project: Project) -> None:
        track = editable_track(project, self.track_id)
        if self.ripple:
            track = open_gap(track, self.clip.start, self.clip.duration)
        project.sequence = project.sequence.with_track(track.with_clips([*track.clips, self.clip]))


class MoveClips(EditCommand):
    """Move clips by `delta` frames. A single clip can also change track."""

    description = "Move clip"

    def __init__(self, clip_ids: Iterable[str], delta: int, target_track: str | None = None) -> None:
        super().__init__()
        self.clip_ids, self.delta, self.target = set(clip_ids), delta, target_track

    def apply(self, project: Project) -> None:
        if self.target is not None and len(self.clip_ids) != 1:
            raise ValidationError("Move one clip at a time to another track.")
        moved: dict[str, list[Clip]] = {}
        for clip_id in self.clip_ids:
            track, clip = editable_clip(project, clip_id)
            target = self.target or track.id
            editable_track(project, target)
            moved.setdefault(target, []).append(replace(clip, start=clip.start + self.delta))
        tracks = []
        for track in project.sequence.tracks:
            kept = [c for c in track.clips if c.id not in self.clip_ids]
            added = moved.get(track.id, [])
            changed = added or len(kept) != len(track.clips)
            tracks.append(track.with_clips(kept + added) if changed else track)
        project.sequence = Sequence(tuple(tracks))


class TrimClip(EditCommand):
    """Move one edge of a clip by `delta` frames (positive = right)."""

    description = "Trim clip"

    def __init__(self, clip_id: str, edge: str, delta: int) -> None:
        super().__init__()
        if edge not in ("start", "end"):
            raise ValueError(edge)
        self.clip_id, self.edge, self.delta = clip_id, edge, delta

    def apply(self, project: Project) -> None:
        track, clip = editable_clip(project, self.clip_id)
        if self.edge == "end":
            new = replace(clip, duration=clip.duration + self.delta)
        else:
            unlimited = project.clip_source_length(clip) is None
            new = replace(
                clip,
                start=clip.start + self.delta,
                duration=clip.duration - self.delta,
                source_in=0 if unlimited else clip.source_in + int(self.delta * clip.speed),
            )
        replace_clip(project, track, new)


def trim_limits(project: Project, track: Track, clip: Clip, edge: str) -> tuple[int, int]:
    """Allowed (min, max) delta for an edge, given neighbours and available footage."""
    length = project.clip_source_length(clip)
    if edge == "start":
        low = max((c.end for c in track.clips if c.end <= clip.start), default=0) - clip.start
        if length is not None:
            low = max(low, -clip.source_in)
        return low, clip.duration - 1
    high = min((c.start for c in track.clips if c.start >= clip.end), default=10**9) - clip.end
    if length is not None:
        high = min(high, length - clip.source_in - clip.duration)
    return 1 - clip.duration, high


class SplitClips(EditCommand):
    description = "Split clip"

    def __init__(self, clip_ids: Iterable[str], at: int) -> None:
        super().__init__()
        self.clip_ids, self.at = list(clip_ids), at

    def apply(self, project: Project) -> None:
        split_any = False
        for clip_id in self.clip_ids:
            track, clip = editable_clip(project, clip_id)
            if not clip.start < self.at < clip.end:
                continue
            offset = self.at - clip.start
            unlimited = project.clip_source_length(clip) is None
            left = replace(clip, duration=offset, fade_out=0)
            right = replace(
                clip,
                id=new_id(),
                start=self.at,
                duration=clip.duration - offset,
                source_in=0 if unlimited else clip.source_in + int(offset * clip.speed),
                fade_in=0,
                transition_in=None,
            )
            others = [c for c in track.clips if c.id != clip.id]
            project.sequence = project.sequence.with_track(track.with_clips([*others, left, right]))
            split_any = True
        if not split_any:
            raise ValidationError("Move the playhead over a clip to split it.")


class DeleteClips(EditCommand):
    def __init__(self, clip_ids: Iterable[str], ripple: bool = False) -> None:
        super().__init__()
        self.clip_ids, self.ripple = set(clip_ids), ripple
        self.description = "Ripple delete" if ripple else "Delete clip"

    def apply(self, project: Project) -> None:
        if not self.clip_ids:
            raise ValidationError("Select a clip to delete.")
        for clip_id in self.clip_ids:
            editable_clip(project, clip_id)
        tracks = []
        for track in project.sequence.tracks:
            removed = [c for c in track.clips if c.id in self.clip_ids]
            if removed:
                kept = [c for c in track.clips if c.id not in self.clip_ids]
                if self.ripple:
                    kept = [
                        replace(c, start=c.start - sum(r.duration for r in removed if r.start < c.start))
                        for c in kept
                    ]
                track = track.with_clips(kept)
            tracks.append(track)
        project.sequence = Sequence(tuple(tracks))


class SetTransition(EditCommand):
    def __init__(self, clip_id: str, transition: Transition | None, gesture: object = None) -> None:
        super().__init__()
        self.clip_id, self.transition = clip_id, transition
        self.gesture = None if gesture is None else (gesture, clip_id)
        self.description = "Change transition" if transition else "Remove transition"

    def apply(self, project: Project) -> None:
        track, clip = editable_clip(project, self.clip_id)
        if self.transition is not None:
            # Checked here because normalisation would otherwise drop it silently.
            if track.kind != "video":
                raise ValidationError("Transitions can only be used on video tracks.")
            if track.clip_before(clip) is None:
                raise ValidationError("A transition needs a clip directly before it, with no gap.")
        replace_clip(project, track, replace(clip, transition_in=self.transition))


class AddTrack(EditCommand):
    """Video and text tracks are added in front; audio tracks at the bottom."""

    def __init__(self, kind: str) -> None:
        super().__init__()
        self.kind, self.track_id = kind, new_id()
        self.description = f"Add {kind} track"

    def apply(self, project: Project) -> None:
        tracks = list(project.sequence.tracks)
        names = {t.name for t in tracks}
        n = 1
        while (name := f"{self.kind.capitalize()} {n}") in names:
            n += 1
        if self.kind == "audio":
            index = len(tracks)
        elif self.kind == "text":
            index = 0
        else:
            index = next((i for i, t in enumerate(tracks) if t.kind != "text"), len(tracks))
        tracks.insert(index, Track(self.track_id, self.kind, name))
        project.sequence = Sequence(tuple(tracks))


class RemoveTrack(EditCommand):
    description = "Delete track"

    def __init__(self, track_id: str) -> None:
        super().__init__()
        self.track_id = track_id

    def apply(self, project: Project) -> None:
        track = editable_track(project, self.track_id)
        if track.clips:
            raise ValidationError(f"Track “{track.name}” is not empty. Delete its clips first.")
        project.sequence = Sequence(tuple(t for t in project.sequence.tracks if t.id != self.track_id))

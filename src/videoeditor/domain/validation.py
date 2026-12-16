"""Invariants from PRD section 5.3."""

from __future__ import annotations

import re
from dataclasses import replace

from .model import Clip, Project, Track
from .transitions import TRANSITION_LABELS


class ValidationError(ValueError):
    """An edit would break a project invariant. The message is shown to the user."""


TRACK_ACCEPTS = {
    "video": {"video", "image", "text"},
    "audio": {"audio"},
    "text": {"text"},
}
_COLOUR = re.compile(r"#([0-9A-Fa-f]{6}|[0-9A-Fa-f]{8})")


def accepts(track_kind: str, clip_kind: str) -> bool:
    return clip_kind in TRACK_ACCEPTS[track_kind]


def _check(ok: bool, message: str) -> None:
    if not ok:
        raise ValidationError(message)


def validate_clip(project: Project, track: Track, clip: Clip) -> None:
    _check(clip.duration > 0, "A clip must be at least one frame long.")
    _check(clip.start >= 0, "A clip cannot start before the beginning of the timeline.")
    _check(clip.source_in >= 0, "There is no earlier footage in this clip.")
    _check(clip.speed > 0, "Clip speed must be greater than zero.")
    _check(0 <= clip.volume <= 2, "Volume must be between 0 and 200 percent.")
    _check(0 <= clip.opacity <= 1, "Opacity must be between 0 and 100 percent.")
    _check(0 < clip.scale <= 20, "Scale must be greater than 0 and at most 2000 percent.")
    _check(clip.fade_in >= 0 and clip.fade_out >= 0, "Fades cannot be negative.")
    _check(
        max(clip.fade_in, clip.fade_out) <= clip.duration, "A fade cannot be longer than its clip."
    )
    if clip.text is None:
        _check(clip.asset_id in project.assets, "The clip's media is not in the project.")
        asset = project.assets[clip.asset_id]
        left, top, right, bottom = clip.crop
        _check(min(clip.crop) >= 0, "Crop values cannot be negative.")
        if asset.width and asset.height:
            _check(
                left + right < asset.width and top + bottom < asset.height,
                "The crop would remove the whole picture.",
            )
        length = project.clip_source_length(clip)
        if length is not None:
            _check(
                clip.source_in + clip.duration * clip.speed <= length,
                "There is no more footage in this clip.",
            )
    else:
        _check(clip.text.font_size > 0, "Font size must be greater than zero.")
        for colour in (clip.text.color, clip.text.background):
            _check(colour is None or bool(_COLOUR.fullmatch(colour)), f"Invalid colour: {colour}")
    kind = project.clip_kind(clip)
    _check(accepts(track.kind, kind), f"“{track.name}” is a {track.kind} track; it cannot hold {kind} clips.")
    for keys in clip.keyframes.values():
        times = [k.time for k in keys]
        _check(times == sorted(set(times)), "Keyframes must be in order with no duplicates.")


def validate_track(project: Project, track: Track) -> None:
    _check(0 <= track.volume <= 2, "Track volume must be between 0 and 200 percent.")
    previous: Clip | None = None
    for clip in track.clips:
        validate_clip(project, track, clip)
        if previous is not None:
            _check(previous.end <= clip.start, "There is already a clip at that position.")
        if clip.transition_in is not None:
            t = clip.transition_in
            _check(track.kind == "video", "Transitions can only be used on video tracks.")
            _check(t.kind in TRANSITION_LABELS, f"Unknown transition: {t.kind}")
            _check(
                previous is not None and previous.end == clip.start,
                "A transition needs a clip directly before it, with no gap.",
            )
            _check(t.duration > 0, "A transition must be at least one frame long.")
            _check(
                t.duration <= min(previous.duration, clip.duration),
                "The transition is longer than one of its clips.",
            )
        previous = clip


def validate_project(project: Project) -> None:
    ids = [t.id for t in project.sequence.tracks] + [c.id for _, c in project.sequence.all_clips()]
    _check(len(ids) == len(set(ids)), "The project contains duplicate ids.")
    for track in project.sequence.tracks:
        validate_track(project, track)


def normalise_track(track: Track) -> Track:
    """Refit transitions and fades after an edit changed a clip's length or neighbours."""
    clips, changed, previous = [], False, None
    for clip in track.clips:
        new = clip
        t = clip.transition_in
        if t is not None:
            if previous is None or previous.end != clip.start:
                new = replace(new, transition_in=None)
            elif t.duration > (limit := min(previous.duration, clip.duration)):
                new = replace(new, transition_in=replace(t, duration=limit))
        if max(new.fade_in, new.fade_out) > new.duration > 0:
            new = replace(
                new,
                fade_in=min(new.fade_in, new.duration),
                fade_out=min(new.fade_out, new.duration),
            )
        changed |= new is not clip
        clips.append(new)
        previous = new
    return replace(track, clips=tuple(clips)) if changed else track

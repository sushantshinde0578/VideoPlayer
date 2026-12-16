"""Commands that change clip and track properties."""

from __future__ import annotations

from dataclasses import replace
from typing import Any

from ..domain.model import Project
from ..domain.validation import ValidationError
from .base import EditCommand
from .timeline_cmds import editable_clip, replace_clip

CLIP_PROPERTIES = frozenset(
    "volume opacity position scale rotation crop fade_in fade_out text".split()
)
TRACK_PROPERTIES = frozenset("name muted locked visible volume".split())


def _prepare(changes: dict[str, Any], allowed: frozenset, gesture: object, target: str):
    if unknown := set(changes) - allowed:
        raise ValueError(f"Not editable: {unknown}")
    return None if gesture is None else (gesture, target, tuple(sorted(changes)))


class SetClipProperties(EditCommand):
    def __init__(self, clip_id: str, gesture: object = None, **changes: Any) -> None:
        super().__init__()
        self.gesture = _prepare(changes, CLIP_PROPERTIES, gesture, clip_id)
        self.clip_id, self.changes = clip_id, changes
        self.description = "Change " + ", ".join(sorted(changes)).replace("_", " ")

    def apply(self, project: Project) -> None:
        track, clip = editable_clip(project, self.clip_id)
        new = replace(clip, **self.changes)
        if max(new.fade_in, new.fade_out) > clip.duration:
            raise ValidationError("A fade cannot be longer than its clip.")
        replace_clip(project, track, new)


class SetTrackProperties(EditCommand):
    def __init__(self, track_id: str, gesture: object = None, **changes: Any) -> None:
        super().__init__()
        self.gesture = _prepare(changes, TRACK_PROPERTIES, gesture, track_id)
        self.track_id, self.changes = track_id, changes
        self.description = "Change track " + ", ".join(sorted(changes))

    def apply(self, project: Project) -> None:
        if not self.changes.get("name", "x").strip():
            raise ValidationError("A track needs a name.")
        track = project.sequence.track(self.track_id)
        project.sequence = project.sequence.with_track(replace(track, **self.changes))

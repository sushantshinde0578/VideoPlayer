"""Commands that change assets and project settings."""

from __future__ import annotations

from dataclasses import replace
from fractions import Fraction

from ..domain.model import Asset, Clip, Project, ProjectSettings, Sequence
from ..domain.time import rescale_frames
from ..domain.validation import ValidationError, validate_project
from .base import EditCommand


class AddAsset(EditCommand):
    description = "Import media"

    def __init__(self, asset: Asset) -> None:
        super().__init__()
        self.asset = asset

    def apply(self, project: Project) -> None:
        project.assets[self.asset.id] = self.asset


class RemoveAsset(EditCommand):
    description = "Remove media"

    def __init__(self, asset_id: str) -> None:
        super().__init__()
        self.asset_id = asset_id

    def apply(self, project: Project) -> None:
        uses = [
            f"• {track.name}, clip {i + 1}"
            for track in project.sequence.tracks
            for i, clip in enumerate(track.clips)
            if clip.asset_id == self.asset_id
        ]
        if uses:
            raise ValidationError("This media is used on the timeline:\n" + "\n".join(uses))
        project.assets.pop(self.asset_id, None)


class RelinkAsset(EditCommand):
    """Point an asset at a new file; clips keep working because the id is unchanged."""

    description = "Relink media"

    def __init__(self, asset_id: str, new: Asset) -> None:
        super().__init__()
        self.asset_id, self.new = asset_id, new

    def apply(self, project: Project) -> None:
        old = project.assets[self.asset_id]
        if old.kind != self.new.kind:
            raise ValidationError(f"Choose a file of type {old.kind}; this one is {self.new.kind}.")
        project.assets[self.asset_id] = replace(self.new, id=self.asset_id)
        try:
            validate_project(project)
        except ValidationError as e:
            raise ValidationError(f"The new file does not fit the existing clips. {e}") from e


class SetProjectSettings(EditCommand):
    """Changing the frame rate rescales clip times so edits keep their real-time position."""

    description = "Change project settings"

    def __init__(self, settings: ProjectSettings) -> None:
        super().__init__()
        self.settings = settings

    def apply(self, project: Project) -> None:
        s, old = self.settings, project.settings
        if not (16 <= s.width <= 8192 and 16 <= s.height <= 8192) or s.width % 2 or s.height % 2:
            raise ValidationError("Width and height must be even numbers from 16 to 8192.")
        if not 1 <= s.fps <= 240:
            raise ValidationError("Frame rate must be between 1 and 240.")
        project.settings = s
        if s.fps != old.fps:
            project.sequence = Sequence(
                tuple(
                    replace(t, clips=tuple(self._rescale(project, c, old.fps) for c in t.clips))
                    for t in project.sequence.tracks
                )
            )

    def _rescale(self, project: Project, clip: Clip, old_fps: Fraction) -> Clip:
        def conv(frames: int) -> int:
            return rescale_frames(frames, old_fps, self.settings.fps)

        start = conv(clip.start)
        duration = max(1, conv(clip.end) - start)
        source_in = conv(clip.source_in)
        length = project.clip_source_length(clip)
        if length is not None:  # rounding may step one frame past the end of the media
            source_in = min(source_in, length - 1)
            duration = min(duration, length - source_in)
        t = clip.transition_in
        return replace(
            clip,
            start=start,
            duration=duration,
            source_in=source_in,
            fade_in=min(duration, conv(clip.fade_in)),
            fade_out=min(duration, conv(clip.fade_out)),
            transition_in=replace(t, duration=max(1, conv(t.duration))) if t else None,
        )

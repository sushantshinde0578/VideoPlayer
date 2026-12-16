"""Command interface and undo stack (PRD 6.3)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Protocol

from ..domain.model import Asset, Project, ProjectSettings, Sequence
from ..domain.validation import normalise_track, validate_track

MAX_UNDO = 200


class Command(Protocol):
    description: str

    def do(self, project: Project) -> None: ...
    def undo(self, project: Project) -> None: ...
    def merge_with(self, other: "Command") -> bool: ...


@dataclass(frozen=True, slots=True)
class _State:
    name: str
    settings: ProjectSettings
    assets: dict[str, Asset]
    sequence: Sequence

    @classmethod
    def capture(cls, p: Project) -> "_State":
        return cls(p.name, p.settings, dict(p.assets), p.sequence)

    def restore(self, p: Project) -> None:
        p.name, p.settings, p.sequence = self.name, self.settings, self.sequence
        p.assets = dict(self.assets)


class EditCommand:
    """Base for all commands; subclasses implement `apply`.

    The model is immutable, so before/after states are just references. Invalid
    results roll back completely and raise ValidationError.
    """

    description = "Edit"
    gesture: object = None  # commands sharing a gesture coalesce into one undo step

    def __init__(self) -> None:
        self._before: _State | None = None
        self._after: _State | None = None

    def apply(self, project: Project) -> None:
        raise NotImplementedError

    def do(self, project: Project) -> None:
        if self._after is not None:  # redo
            self._after.restore(project)
            return
        before = _State.capture(project)
        try:
            self.apply(project)
            project.sequence = Sequence(tuple(normalise_track(t) for t in project.sequence.tracks))
            unchanged = {id(t) for t in before.sequence.tracks}
            if project.settings != before.settings or project.assets != before.assets:
                unchanged.clear()
            for track in project.sequence.tracks:
                if id(track) not in unchanged:
                    validate_track(project, track)
        except Exception:
            before.restore(project)
            raise
        self._before, self._after = before, _State.capture(project)

    def undo(self, project: Project) -> None:
        assert self._before is not None, "undo before do"
        self._before.restore(project)

    @property
    def changed(self) -> bool:
        return self._before != self._after

    def merge_with(self, other: Command) -> bool:
        """Absorb a later command from the same drag."""
        if self.gesture is None or type(other) is not type(self) or other.gesture != self.gesture:
            return False
        self._after = other._after
        return True


class CommandStack:
    _LOST = object()  # marks a saved state that undo can no longer reach

    def __init__(self, project: Project, limit: int = MAX_UNDO) -> None:
        self.project = project
        self.limit = limit
        self.undo_stack: list[Command] = []
        self.redo_stack: list[Command] = []
        self.on_change: Callable[[], None] = lambda: None
        self._saved: object = None

    def execute(self, command: Command) -> None:
        command.do(self.project)
        if not getattr(command, "changed", True):
            return
        if any(c is self._saved for c in self.redo_stack):
            self._saved = self._LOST
        self.redo_stack.clear()
        top = self._top()
        if top is None or top is self._saved or not top.merge_with(command):
            self.undo_stack.append(command)
            if len(self.undo_stack) > self.limit:
                dropped = self.undo_stack.pop(0)
                if self._saved is None or self._saved is dropped:
                    self._saved = self._LOST
        self.on_change()

    def undo(self) -> str | None:
        if not self.undo_stack:
            return None
        command = self.undo_stack.pop()
        command.undo(self.project)
        self.redo_stack.append(command)
        self.on_change()
        return command.description

    def redo(self) -> str | None:
        if not self.redo_stack:
            return None
        command = self.redo_stack.pop()
        command.do(self.project)
        self.undo_stack.append(command)
        self.on_change()
        return command.description

    def _top(self) -> Command | None:
        return self.undo_stack[-1] if self.undo_stack else None

    @property
    def dirty(self) -> bool:
        return self._top() is not self._saved

    def mark_saved(self) -> None:
        self._saved = self._top()

    def mark_unsaved(self) -> None:
        """After restoring a backup, nothing on disk matches this state."""
        self._saved = self._LOST

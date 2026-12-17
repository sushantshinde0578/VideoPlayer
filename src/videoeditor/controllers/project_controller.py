"""Owns the open project: commands, selection, media import, saving and autosave."""

from __future__ import annotations

import logging
from dataclasses import replace
from pathlib import Path

from PySide6.QtCore import QObject, QTimer, Signal

from ..commands.base import CommandStack, EditCommand
from ..commands.project_cmds import AddAsset, RelinkAsset
from ..commands.timeline_cmds import InsertClip
from ..domain.effects import TextProps
from ..domain.model import DEFAULT_STILL_SECONDS, Asset, Clip, Project, Track, new_id
from ..domain.time import seconds_to_frames
from ..domain.validation import ValidationError, accepts
from ..services import autosave, ffprobe, thumbnails
from ..services.project_storage import load_project, save_project
from ..services.settings import Settings
from .tasks import TaskRunner

log = logging.getLogger(__name__)


class ProjectController(QObject):
    project_opened = Signal()  # a different project is now open
    changed = Signal()  # the open project was edited
    selection_changed = Signal()
    media_changed = Signal()  # pending imports, thumbnails, waveforms or offline state
    message = Signal(str)  # brief note for the status bar
    import_failed = Signal(list)  # [(file name, reason)]

    def __init__(self, settings: Settings, tasks: TaskRunner) -> None:
        super().__init__()
        self.settings, self.tasks = settings, tasks
        self.project: Project | None = None
        self.path: Path | None = None
        self.stack: CommandStack | None = None
        self.selection: set[str] = set()
        self.pending: dict[str, str] = {}  # task id -> path being probed
        self.offline: set[str] = set()
        self.thumbs: dict[str, str] = {}  # asset id -> PNG path
        self.peaks: dict[str, object] = {}  # asset id -> numpy array, None while loading
        self._failures: list[tuple[str, str]] = []
        self._backed_up: object = None
        self._autosave = QTimer(self)
        self._autosave.timeout.connect(self.autosave)
        self.apply_settings()

    def apply_settings(self) -> None:
        self._autosave.start(self.settings.autosave_seconds * 1000)

    # --- lifecycle -------------------------------------------------------

    def open_project(self, project: Project, path: Path, unsaved: bool = False) -> None:
        self.project, self.path = project, Path(path)
        self.stack = CommandStack(project)
        if unsaved:
            self.stack.mark_unsaved()
        self.stack.on_change = self._on_stack_change
        self.selection = set()
        self.pending, self.offline = {}, set()
        self.thumbs, self.peaks, self._failures = {}, {}, []
        self._backed_up = None
        self._media_assets = None
        self.settings.add_recent(str(self.path))
        log.info("Opened project %s", self.path)
        self._sync_media()
        self.project_opened.emit()
        self.changed.emit()
        self.selection_changed.emit()

    def load(self, path: Path) -> None:
        """Raises ProjectFileError if the file cannot be opened."""
        self.open_project(load_project(Path(path)), path)

    def save(self, path: Path | None = None) -> None:
        """Raises OSError if the file cannot be written."""
        target = Path(path or self.path)
        old_id, old_name = self.project.id, self.project.name
        if target != self.path:  # Save As makes an independent project
            self.project.id, self.project.name = new_id(), target.stem
        try:
            save_project(self.project, target)
        except OSError:
            self.project.id, self.project.name = old_id, old_name
            raise
        autosave.remove_backup(old_id)
        self.path = target
        self.stack.mark_saved()
        self.settings.add_recent(str(target))
        log.info("Saved project %s", target)
        self.changed.emit()

    def close(self) -> None:
        """Forget the project without saving; the caller has already asked."""
        if self.project:
            autosave.remove_backup(self.project.id)
        self.project = self.path = self.stack = None
        self.selection = set()

    @property
    def dirty(self) -> bool:
        return bool(self.stack and self.stack.dirty)

    def autosave(self) -> None:
        if not self.dirty:
            return
        state = (self.project.sequence, dict(self.project.assets), self.project.settings)
        if state == self._backed_up:
            return
        try:
            autosave.write_backup(self.project, self.path)
            self._backed_up = state
            log.info("Autosaved %s", self.project.name)
        except OSError as e:
            log.error("Autosave failed: %s", e)
            self.message.emit("Autosave failed. Save your project to a drive with free space.")

    # --- editing ---------------------------------------------------------

    def execute(self, command: EditCommand) -> bool:
        """Run a command; a rejected edit becomes a status bar message."""
        try:
            self.stack.execute(command)
        except ValidationError as e:
            log.info("Edit refused: %s: %s", command.description, e)
            self.message.emit(str(e).replace("\n", " "))
            return False
        log.info("Edit: %s", command.description)
        return True

    def can_execute(self, command: EditCommand) -> str | None:
        """Try on a copy. Returns None when allowed, otherwise the reason."""
        try:
            command.do(self.project.snapshot())
        except ValidationError as e:
            return str(e)
        return None

    def undo(self) -> None:
        if self.stack and (what := self.stack.undo()):
            self.message.emit(f"Undid: {what}")

    def redo(self) -> None:
        if self.stack and (what := self.stack.redo()):
            self.message.emit(f"Redid: {what}")

    def _on_stack_change(self) -> None:
        existing = {c.id for _, c in self.project.sequence.all_clips()}
        if not self.selection <= existing:
            self.select(self.selection & existing)
        self._sync_media()
        self.changed.emit()

    def select(self, clip_ids: set[str]) -> None:
        clip_ids = set(clip_ids)
        if clip_ids != self.selection:
            self.selection = clip_ids
            self.selection_changed.emit()

    def selected_clip(self) -> tuple[Track, Clip] | None:
        if len(self.selection) != 1:
            return None
        return self.project.sequence.find_clip(next(iter(self.selection)))

    def make_clip(self, asset: Asset, start: int) -> Clip:
        fps = self.project.settings.fps
        length = asset.length_frames(fps) or seconds_to_frames(DEFAULT_STILL_SECONDS, fps)
        return Clip(new_id(), asset.id, start, length)

    def append_asset(self, asset_id: str) -> None:
        """Add to the end of the front-most unlocked track that accepts it."""
        asset = self.project.assets[asset_id]
        tracks = [t for t in self.project.sequence.tracks if accepts(t.kind, asset.kind) and not t.locked]
        if not tracks:
            self.message.emit(f"Add an unlocked {'audio' if asset.kind == 'audio' else 'video'} track first.")
            return
        track = tracks[-1] if asset.kind != "audio" else tracks[0]
        clip = self.make_clip(asset, max((c.end for c in track.clips), default=0))
        if self.execute(InsertClip(track.id, clip)):
            self.select({clip.id})

    def add_title(self, at: int) -> None:
        """Put a new title at `at` on the first text track with room, else the next free spot."""
        tracks = [t for t in self.project.sequence.tracks if t.kind == "text" and not t.locked]
        if not tracks:
            self.message.emit("Add an unlocked text track first.")
            return
        length = seconds_to_frames(DEFAULT_STILL_SECONDS, self.project.settings.fps)
        size = max(12, round(self.project.settings.height / 11))
        clip = Clip(new_id(), None, at, length, text=TextProps(font_size=size))
        for track in tracks:
            if self.can_execute(InsertClip(track.id, clip)) is None:
                break
        else:
            track = tracks[0]
            clip = replace(clip, start=max(c.end for c in track.clips))
        if self.execute(InsertClip(track.id, clip)):
            self.select({clip.id})

    # --- media -----------------------------------------------------------

    def import_files(self, paths: list[str]) -> None:
        known = {a.path.lower() for a in self.project.assets.values()}
        for path in paths:
            path = str(Path(path).absolute())
            if path.lower() in known or path in self.pending.values():
                self.message.emit(f"{Path(path).name} is already in the bin.")
                continue
            token = new_id()
            self.pending[token] = path
            self.tasks.run(
                f"Importing {Path(path).name}",
                lambda p=path: ffprobe.probe(p),
                lambda asset, t=token: self._probed(t, asset, None),
                lambda error, t=token: self._probed(t, None, error),
            )
        self.media_changed.emit()

    def _probed(self, token: str, asset: Asset | None, error: Exception | None) -> None:
        path = self.pending.pop(token, None)
        if path is None:
            return  # another project was opened meanwhile
        if asset is not None:
            self.execute(AddAsset(asset))
        else:
            log.error("Import failed for %s: %s", path, error)
            self._failures.append((Path(path).name, str(error)))
        self.media_changed.emit()
        if not self.pending and self._failures:
            failures, self._failures = self._failures, []
            self.import_failed.emit(failures)

    def relink(self, asset_id: str, path: str) -> None:
        project = self.project

        def done(asset: Asset) -> None:
            if self.project is project and self.execute(RelinkAsset(asset_id, asset)):
                self.message.emit(f"Relinked {asset.name}.")

        def failed(error: Exception) -> None:
            if self.project is project:
                self.import_failed.emit([(Path(path).name, str(error))])

        self.tasks.run(f"Checking {Path(path).name}", lambda: ffprobe.probe(path), done, failed)

    def _sync_media(self) -> None:
        """After assets change, refresh offline state and drop stale thumbnails."""
        assets = self.project.assets
        if assets == self._media_assets:
            return
        previous = self._media_assets or {}
        self._media_assets = dict(assets)
        for asset_id in [*self.thumbs, *self.peaks]:
            if assets.get(asset_id) != previous.get(asset_id):
                self.thumbs.pop(asset_id, None)
                self.peaks.pop(asset_id, None)
        self.check_offline(force=True)

    def check_offline(self, force: bool = False) -> None:
        """Cheap; called when the window is activated and after asset changes."""
        if not self.project:
            return
        offline = {a.id for a in self.project.assets.values() if not ffprobe.is_online(a)}
        if offline != self.offline or force:
            self.offline = offline
            self.media_changed.emit()

    def thumbnail(self, asset: Asset) -> str | None:
        """Cached PNG path, or None while it is generated in the background."""
        return self._fetch(self.thumbs, asset, "Thumbnail", lambda: str(thumbnails.thumbnail(asset)))

    def waveform(self, asset: Asset):
        return self._fetch(self.peaks, asset, "Waveform", lambda: thumbnails.waveform_peaks(asset))

    def _fetch(self, store: dict, asset: Asset, what: str, work):
        if asset.id not in store and asset.id not in self.offline:
            store[asset.id] = None

            def done(result) -> None:
                if store.get(asset.id, 0) is None:  # not dropped or replaced meanwhile
                    store[asset.id] = result
                    self.media_changed.emit()

            self.tasks.run(f"{what}: {asset.name}", work, done)
        return store.get(asset.id)

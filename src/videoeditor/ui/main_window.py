"""Main window: menus, toolbar, dock layout, and project file handling."""

from __future__ import annotations

import logging
import os
from pathlib import Path

from PySide6.QtCore import QByteArray, QEvent, Qt, QTimer
from PySide6.QtGui import QAction, QIcon, QKeySequence
from PySide6.QtWidgets import (
    QApplication, QDockWidget, QFileDialog, QLabel, QMainWindow, QMenu, QMessageBox, QToolBar,
)  # fmt: skip

from ..commands.project_cmds import SetProjectSettings
from ..commands.timeline_cmds import AddTrack
from ..controllers.playback import PlaybackController
from ..controllers.project_controller import ProjectController
from ..controllers.tasks import TaskRunner
from ..domain.time import nominal_rate
from ..resources import asset_path, log_dir
from ..services import autosave
from ..services.project_storage import PROJECT_SUFFIX, ProjectFileError, ProjectTooNewError, save_project
from ..services.settings import PREVIEW_QUALITIES, Settings
from . import theme
from .app_dialogs import SettingsDialog, ShortcutsDialog, show_about
from .bin_panel import BinPanel
from .export_dialog import ExportDialog
from .inspector_panel import InspectorPanel
from .preview_panel import PreviewPanel
from .project_dialogs import NewProjectDialog, ProjectSettingsDialog
from .shortcuts import SHORTCUTS
from .start_screen import StartScreen
from .timeline.timeline_view import TimelinePanel

log = logging.getLogger(__name__)
PROJECT_FILTER = f"VideoEditor projects (*{PROJECT_SUFFIX})"
LAYOUT_VERSION = 1


class MainWindow(QMainWindow):
    def __init__(self, settings: Settings) -> None:
        super().__init__()
        self.settings = settings
        self.tasks = TaskRunner()
        self.controller = ProjectController(settings, self.tasks)
        self.playback = PlaybackController(settings.cache_mb, PREVIEW_QUALITIES[settings.preview_quality])
        self.setWindowIcon(QIcon(str(asset_path("icon.ico"))))
        self.setDockNestingEnabled(True)
        self.resize(1360, 820)

        self.start = StartScreen()
        self.setCentralWidget(self.start)
        self.bin = BinPanel(self.controller)
        self.preview = PreviewPanel(self.playback, settings)
        self.inspector = InspectorPanel(self.controller)
        self.timeline = TimelinePanel(self.controller, self.playback)
        self.docks = [
            self._dock("Media", "bin", self.bin),
            self._dock("Preview", "preview", self.preview),
            self._dock("Inspector", "inspector", self.inspector),
            self._dock("Timeline", "timeline", self.timeline),
        ]
        self.actions_: dict[str, QAction] = {}
        self._build_actions()
        self._build_status_bar()
        self.reset_layout()
        if settings.geometry:
            self.restoreGeometry(QByteArray.fromBase64(settings.geometry.encode()))
        if settings.layout:
            self.restoreState(QByteArray.fromBase64(settings.layout.encode()), LAYOUT_VERSION)

        self.start.new_requested.connect(self.new_project)
        self.start.open_requested.connect(self.choose_project)
        self.start.recent_requested.connect(lambda p: self.open_path(Path(p)))
        self.controller.project_opened.connect(lambda: self.playback.seek(0))
        self.controller.changed.connect(self._project_changed)
        self.controller.selection_changed.connect(self._update_actions)
        self.controller.media_changed.connect(self._media_changed)
        self.controller.message.connect(lambda text: self.statusBar().showMessage(text, 6000))
        self.controller.import_failed.connect(self._import_failed)
        self.tasks.active_changed.connect(self._show_tasks)
        self._offline: set[str] = set()
        self._show_editor(False)

    # --- construction ----------------------------------------------------

    def _dock(self, title: str, name: str, widget) -> QDockWidget:
        dock = QDockWidget(title, self)
        dock.setObjectName(name)
        dock.setWidget(widget)
        return dock

    def reset_layout(self) -> None:
        bin_, preview, inspector, timeline = self.docks
        area = Qt.DockWidgetArea
        for dock in self.docks:
            dock.setFloating(False)
        self.addDockWidget(area.TopDockWidgetArea, bin_)
        self.splitDockWidget(bin_, preview, Qt.Orientation.Horizontal)
        self.splitDockWidget(preview, inspector, Qt.Orientation.Horizontal)
        self.addDockWidget(area.BottomDockWidgetArea, timeline)
        if self.controller.project:
            for dock in self.docks:
                dock.show()
            QTimer.singleShot(0, self._size_docks)

    def _size_docks(self) -> None:
        """Default proportions. Qt ignores sizes for panels that are not shown yet."""
        bin_, preview, inspector, timeline = self.docks
        self.resizeDocks([bin_, preview, inspector], [290, 740, 320], Qt.Orientation.Horizontal)
        self.resizeDocks([bin_, timeline], [430, 300], Qt.Orientation.Vertical)

    def _action(self, name: str, text: str, slot, icon: str | None = None) -> QAction:
        action = QAction(text, self)
        if name in SHORTCUTS:
            keys, description = SHORTCUTS[name]
            action.setShortcuts([QKeySequence(k) for k in keys])
            shown = action.shortcut().toString(QKeySequence.SequenceFormat.NativeText)
            action.setToolTip(f"{description} ({shown})")
        action.setData(icon)
        action.triggered.connect(lambda _=False: slot())
        self.addAction(action)
        self.actions_[name] = action
        return action

    def _build_actions(self) -> None:
        a, tl, pb = self._action, self.timeline, self.playback
        menus = self.menuBar()
        file = menus.addMenu("&File")
        file.addAction(a("new", "&New project…", self.new_project, "new"))
        file.addAction(a("open", "&Open…", self.choose_project, "open"))
        self.recent_menu: QMenu = file.addMenu("Open &recent")
        self.recent_menu.aboutToShow.connect(self._fill_recent)
        file.addAction(a("save", "&Save", self.save, "save"))
        file.addAction(a("save_as", "Save &as…", self.save_as))
        file.addSeparator()
        file.addAction(a("import", "&Import media…", self.bin.choose_files, "import"))
        file.addAction(a("export", "&Export video…", self.export, "export"))
        file.addSeparator()
        file.addAction(a("project_settings", "&Project settings…", self.project_settings))
        file.addAction(a("close_project", "&Close project", self.close_project))
        file.addSeparator()
        file.addAction(a("quit", "E&xit", self.close))

        edit = menus.addMenu("&Edit")
        edit.addAction(a("undo", "&Undo", self.controller.undo, "undo"))
        edit.addAction(a("redo", "&Redo", self.controller.redo, "redo"))
        edit.addSeparator()
        edit.addAction(a("split", "&Split at playhead", tl.split, "split"))
        edit.addAction(a("delete", "&Delete", lambda: tl.delete(), "delete"))
        edit.addAction(a("ripple_delete", "Delete and &close gap", lambda: tl.delete(ripple=True)))
        edit.addAction(a("select_all", "Select &all", tl.select_all))
        edit.addSeparator()
        edit.addAction(a("settings", "Se&ttings…", self.app_settings))

        insert = menus.addMenu("&Insert")
        insert.addAction(a("to_timeline", "Selected &media at end of track", self.bin.add_selected_to_timeline))
        insert.addAction(a("title", "&Title at playhead", lambda: self.controller.add_title(pb.position), "text"))
        self.actions_["title"].setToolTip("Add a title at the playhead")
        insert.addSeparator()
        for kind in ("video", "audio", "text"):
            add = lambda k=kind: self.controller.execute(AddTrack(k))  # noqa: E731
            insert.addAction(a(f"track_{kind}", f"{kind.capitalize()} track", add))

        play = menus.addMenu("&Playback")
        for name, text, slot in (
            ("play", "&Play or pause", pb.toggle),
            ("reverse", "Play in &reverse", lambda: pb.shuttle(-1)),
            ("pause", "&Stop shuttling", pb.pause),
            ("forward", "Play &forward", lambda: pb.shuttle(1)),
            ("stop", "Stop and return to start", pb.stop),
            ("prev_frame", "Previous frame", lambda: pb.step(-1)),
            ("next_frame", "Next frame", lambda: pb.step(1)),
            ("prev_second", "Back one second", lambda: pb.step(-self._second())),
            ("next_second", "Forward one second", lambda: pb.step(self._second())),
            ("go_start", "Go to start", lambda: pb.seek(0)),
            ("go_end", "Go to end", lambda: pb.seek(pb.project.sequence.duration)),
        ):
            play.addAction(a(name, text, slot))
        play.addSeparator()
        loop = QAction("&Loop playback", self, checkable=True)
        loop.toggled.connect(self.preview.buttons["loop"].setChecked)
        self.preview.buttons["loop"].toggled.connect(loop.setChecked)
        play.addAction(loop)

        view = menus.addMenu("&View")
        view.addAction(a("zoom_in", "Zoom &in", lambda: tl.zoom_by(1.4), "zoom_in"))
        view.addAction(a("zoom_out", "Zoom &out", lambda: tl.zoom_by(1 / 1.4), "zoom_out"))
        view.addAction(a("fit", "&Fit timeline to window", tl.zoom_to_fit, "fit"))
        self.actions_["fit"].setToolTip("Fit the whole timeline in the window")
        snap = a("snap", "&Snapping", lambda: tl.set_snapping(self.actions_["snap"].isChecked()))
        snap.setCheckable(True)
        snap.setChecked(self.settings.snapping)
        view.addAction(snap)
        view.addSeparator()
        for dock in self.docks:
            view.addAction(dock.toggleViewAction())
        view.addAction(a("reset_layout", "&Reset panel layout", self.reset_layout))

        help_ = menus.addMenu("&Help")
        help_.addAction(a("shortcuts", "&Keyboard shortcuts", lambda: ShortcutsDialog(self).exec()))
        help_.addAction(a("logs", "Open &log folder", lambda: os.startfile(log_dir())))
        help_.addAction(a("about", "&About VideoEditor", lambda: show_about(self)))

        self.toolbar = QToolBar("Tools")
        self.toolbar.setObjectName("tools")
        self.addToolBar(self.toolbar)
        labelled = {"import": "Import", "title": "Add title", "snap": "Snap", "export": "Export"}
        for group in (("new", "open", "save"), ("import", "title"), ("undo", "redo"),
                      ("split", "delete"), ("snap", "zoom_out", "zoom_in", "fit"), ("export",)):  # fmt: skip
            for name in group:
                self.toolbar.addAction(self.actions_[name])
                if name in labelled:
                    self.actions_[name].setIconText(labelled[name])
                    button = self.toolbar.widgetForAction(self.actions_[name])
                    button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
            self.toolbar.addSeparator()
        self.editor_actions = [
            action for name, action in self.actions_.items()
            if name not in {"new", "open", "quit", "settings", "shortcuts", "logs", "about"}
        ]  # fmt: skip
        self.refresh_icons()

    def _build_status_bar(self) -> None:
        self.task_label = QLabel()
        self.project_label = QLabel()
        self.statusBar().addPermanentWidget(self.task_label)
        self.statusBar().addPermanentWidget(self.project_label)

    def refresh_icons(self) -> None:
        for action in self.actions_.values():
            if action.data():
                action.setIcon(theme.icon(action.data()))
        self.preview.refresh()
        self.timeline.headers.sync()
        self.bin.refresh()

    def _second(self) -> int:
        return nominal_rate(self.playback.project.settings.fps)

    # --- state -----------------------------------------------------------

    def _show_editor(self, on: bool) -> None:
        self.start.setVisible(not on)
        for dock in self.docks:
            if not on or dock.isHidden():
                dock.setVisible(on)
        self.toolbar.setVisible(on)
        if not on:
            self.start.show_recent(self.settings.recent)
            self.setWindowTitle("VideoEditor")
            self.project_label.clear()
        self._update_actions()

    def _project_changed(self) -> None:
        if self.start.isVisibleTo(self):
            self._show_editor(True)
            if not self.settings.layout:
                QTimer.singleShot(0, self._size_docks)
        self.playback.set_project(self.controller.project)
        project, dirty = self.controller.project, self.controller.dirty
        self.setWindowTitle(f"{project.name}{' *' if dirty else ''} - VideoEditor")
        self.project_label.setText(project.name + (" (unsaved changes)" if dirty else ""))
        self._update_actions()

    def _media_changed(self) -> None:
        if self.controller.offline != self._offline:
            self._offline = set(self.controller.offline)
            self.playback.refresh()

    def _update_actions(self) -> None:
        stack = self.controller.stack
        for action in self.editor_actions:
            action.setEnabled(stack is not None)
        if stack is None:
            return
        undo, redo = stack.undo_stack, stack.redo_stack
        self.actions_["undo"].setEnabled(bool(undo))
        self.actions_["undo"].setText(f"&Undo {undo[-1].description.lower()}" if undo else "&Undo")
        self.actions_["redo"].setEnabled(bool(redo))
        self.actions_["redo"].setText(f"&Redo {redo[-1].description.lower()}" if redo else "&Redo")
        for name in ("delete", "ripple_delete"):
            self.actions_[name].setEnabled(bool(self.controller.selection))

    def _show_tasks(self, labels: list[str]) -> None:
        more = f" (+{len(labels) - 1})" if len(labels) > 1 else ""
        self.task_label.setText(labels[0] + "…" + more if labels else "")

    def _import_failed(self, failures: list[tuple[str, str]]) -> None:
        lines = "\n\n".join(f"{name}\n{reason}" for name, reason in failures)
        QMessageBox.warning(self, "Some files could not be imported", lines)

    def changeEvent(self, event) -> None:
        super().changeEvent(event)
        if event.type() == QEvent.Type.ActivationChange and self.isActiveWindow():
            self.controller.check_offline()

    # --- project files ---------------------------------------------------

    def new_project(self) -> None:
        dialog = NewProjectDialog(self)
        if not dialog.exec() or not self.confirm_discard():
            return
        try:
            save_project(dialog.project, dialog.path)
        except OSError as e:
            self._save_error(e)
            return
        self._leave_project()
        self.controller.open_project(dialog.project, dialog.path)

    def choose_project(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Open project", "", PROJECT_FILTER)
        if path:
            self.open_path(Path(path))

    def open_path(self, path: Path) -> None:
        if not self.confirm_discard():
            return
        previous = self.controller.project
        try:
            self.controller.load(path)
        except ProjectTooNewError as e:
            QMessageBox.warning(self, "Update needed", str(e))
        except ProjectFileError as e:
            log.error("Could not open %s: %s", path, e)
            self._offer_backup(path, e)
        else:
            if previous is not None:  # its unsaved changes were just discarded or saved
                autosave.remove_backup(previous.id)
            if self.controller.offline:
                count = len(self.controller.offline)
                self.statusBar().showMessage(
                    f"{count} media file{'s are' if count > 1 else ' is'} missing. "
                    "Right-click in the bin to relink.", 10000
                )  # fmt: skip

    def _offer_backup(self, path: Path, error: ProjectFileError) -> None:
        backup = autosave.find_for_path(path)
        if backup is None:
            QMessageBox.critical(self, "Project could not be opened", str(error))
            return
        answer = QMessageBox.question(
            self, "Project could not be opened", f"{error}\n\nOpen the latest autosaved backup instead?"
        )
        if answer == QMessageBox.StandardButton.Yes:
            self._open_backup(backup)

    def _open_backup(self, backup: autosave.Backup) -> None:
        try:
            project = backup.load()
        except ProjectFileError as e:
            QMessageBox.critical(self, "Backup could not be opened", str(e))
            return
        self.controller.open_project(project, backup.project_path, unsaved=True)

    def offer_recovery(self) -> None:
        """Called once at startup."""
        for backup in autosave.find_recoverable():
            answer = QMessageBox.question(
                self, "Recover project?",
                f"VideoEditor closed unexpectedly while “{backup.name}” had unsaved changes.\n\n"
                "Restore them? Choosing No deletes the backup.",
            )  # fmt: skip
            if answer == QMessageBox.StandardButton.Yes:
                self._open_backup(backup)
                return
            backup.file.unlink(missing_ok=True)

    def save(self) -> bool:
        return self._save_to(None)

    def save_as(self) -> bool:
        path, _ = QFileDialog.getSaveFileName(
            self, "Save project as", str(self.controller.path), PROJECT_FILTER
        )
        if not path:
            return False
        if not path.lower().endswith(PROJECT_SUFFIX):
            path += PROJECT_SUFFIX
        return self._save_to(Path(path))

    def _save_to(self, path: Path | None) -> bool:
        try:
            self.controller.save(path)
        except OSError as e:
            self._save_error(e)
            return False
        self.statusBar().showMessage("Project saved", 4000)
        return True

    def _save_error(self, error: OSError) -> None:
        log.error("Save failed: %s", error)
        QMessageBox.critical(
            self, "Project not saved",
            f"The project could not be saved: {error.strerror or error}\n\n"
            "Check that the folder exists and has free space, or use Save As.",
        )  # fmt: skip

    def confirm_discard(self) -> bool:
        """Ask about unsaved changes. False means the user wants to stay."""
        if not self.controller.dirty:
            return True
        button = QMessageBox.StandardButton
        answer = QMessageBox.question(
            self, "Save changes?", f"Save changes to “{self.controller.project.name}”?",
            button.Save | button.Discard | button.Cancel, button.Save,
        )  # fmt: skip
        if answer == button.Save:
            return self.save()
        return answer == button.Discard

    def _leave_project(self) -> None:
        self.playback.set_project(None)
        self.controller.close()

    def close_project(self) -> None:
        if self.confirm_discard():
            self._save_layout()
            self._leave_project()
            self._show_editor(False)

    def _fill_recent(self) -> None:
        self.recent_menu.clear()
        for path in self.settings.recent:
            self.recent_menu.addAction(path, lambda p=path: self.open_path(Path(p)))
        if not self.settings.recent:
            self.recent_menu.addAction("No recent projects").setEnabled(False)

    # --- dialogs ---------------------------------------------------------

    def export(self) -> None:
        self.playback.pause()
        self.controller.check_offline()
        ExportDialog(
            self.controller.project, self.controller.path.parent, self.settings.scratch_folder, self
        ).exec()

    def project_settings(self) -> None:
        dialog = ProjectSettingsDialog(self.controller.project.settings, self)
        if dialog.exec():
            self.controller.execute(SetProjectSettings(dialog.chosen()))

    def app_settings(self) -> None:
        if not SettingsDialog(self.settings, self).exec():
            return
        theme.apply_theme(QApplication.instance(), self.settings.theme)
        self.refresh_icons()
        self.controller.apply_settings()
        self.playback.cache.set_budget(self.settings.cache_mb)
        self.preview.quality.setCurrentText(self.settings.preview_quality)

    # --- shutdown --------------------------------------------------------

    def _save_layout(self) -> None:
        self.settings.geometry = bytes(self.saveGeometry().toBase64()).decode()
        if self.controller.project:  # the start screen hides the panels
            self.settings.layout = bytes(self.saveState(LAYOUT_VERSION).toBase64()).decode()
        self.settings.save()

    def closeEvent(self, event) -> None:
        if not self.confirm_discard():
            event.ignore()
            return
        self._save_layout()
        self.shutdown()
        event.accept()

    def shutdown(self) -> None:
        self.controller.close()
        self.playback.close()
        self.tasks.shutdown()

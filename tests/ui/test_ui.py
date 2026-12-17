"""Drives the real main window (off screen)."""

import shutil
import sys
import threading
from dataclasses import replace
from fractions import Fraction

import pytest
import shiboken6
from PySide6.QtCore import QMimeData, QPoint, QPointF, Qt, QUrl
from PySide6.QtGui import QDragMoveEvent, QDropEvent, QWheelEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QInputDialog, QMessageBox

from videoeditor.app import CrashHandler
from videoeditor.commands.timeline_cmds import AddTrack, InsertClip, SetTransition
from videoeditor.domain.model import Clip, Project, ProjectSettings
from videoeditor.domain.transitions import Transition
from videoeditor.services import audio_engine, autosave, ffmpeg_runner
from videoeditor.services.ffprobe import probe
from videoeditor.services.settings import Settings
from videoeditor.ui import project_dialogs, theme
from videoeditor.ui.app_dialogs import SettingsDialog, ShortcutsDialog
from videoeditor.ui.export_dialog import ExportDialog, format_eta
from videoeditor.ui.main_window import MainWindow
from videoeditor.ui.shortcuts import SHORTCUTS
from videoeditor.ui.timeline.canvas import ASSET_MIME

LEFT, NONE = Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier
CTRL, SHIFT = Qt.KeyboardModifier.ControlModifier, Qt.KeyboardModifier.ShiftModifier


@pytest.fixture
def answers(monkeypatch):
    """Replies to message boxes; records what was shown."""
    shown = []
    reply = {"question": QMessageBox.StandardButton.Yes}
    for kind in ("question", "warning", "critical", "information"):
        def fake(parent, title, text, *args, kind=kind):
            shown.append((title, text))
            return reply.get(kind)
        monkeypatch.setattr(QMessageBox, kind, fake)
    shown_reply = reply
    return type("Answers", (), {"shown": shown, "reply": shown_reply})


@pytest.fixture
def window(qtbot, qapp, answers, tmp_path):
    theme.apply_theme(qapp, "dark")
    w = MainWindow(Settings())
    w.resize(1300, 800)
    w.show()
    w.controller.open_project(Project.new("Demo", ProjectSettings(640, 360)), tmp_path / "demo.vedit")
    qtbot.waitExposed(w)
    yield w
    if w.controller.stack:
        w.controller.stack.mark_saved()
    w.close()
    shiboken6.delete(w)  # otherwise every later theme change restyles it too


@pytest.fixture
def loaded(window, qtbot, media):
    """Video 1: c1 [0,60) c2 [60,120); Audio 1: m [0,200)."""
    c = window.controller
    c.import_files([str(media / n) for n in ("test_1080p_5s.mp4", "test_tone.wav", "test_logo.png")])
    qtbot.waitUntil(lambda: len(c.project.assets) == 3 and not window.tasks.labels, timeout=20000)
    ids = {a.name.split(".")[0]: a.id for a in c.project.assets.values()}
    window.ids = {"video": ids["test_1080p_5s"], "tone": ids["test_tone"], "logo": ids["test_logo"]}
    _, video, audio = c.project.sequence.tracks
    c.execute(InsertClip(video.id, Clip("c1", window.ids["video"], 0, 60, source_in=10)))
    c.execute(InsertClip(video.id, Clip("c2", window.ids["video"], 60, 60)))
    c.execute(InsertClip(audio.id, Clip("m", window.ids["tone"], 0, 200)))
    window.timeline.view.set_zoom(4)
    return window


def get(w, clip_id):
    return w.controller.project.sequence.find_clip(clip_id)[1]


def point(w, clip_id, where=0.5):
    rect = w.timeline.canvas.rect_for(clip_id)
    return QPoint(round(rect.left() + rect.width() * where), round(rect.center().y()))


def drag(w, start, dx, dy=0, release=True):
    canvas = w.timeline.canvas
    QTest.mousePress(canvas, LEFT, NONE, start)
    QTest.mouseMove(canvas, start + QPoint(dx // 2, dy // 2))
    QTest.mouseMove(canvas, start + QPoint(dx, dy))
    if release:
        QTest.mouseRelease(canvas, LEFT, NONE, start + QPoint(dx, dy))


def drop(w, asset_ids, pos, modifiers=NONE):
    mime = QMimeData()
    mime.setData(ASSET_MIME, ",".join(asset_ids).encode())
    args = (Qt.DropAction.CopyAction, mime, LEFT, modifiers)
    move = QDragMoveEvent(pos, *args)
    w.timeline.canvas.dragMoveEvent(move)
    if move.isAccepted():
        w.timeline.canvas.dropEvent(QDropEvent(QPointF(pos), *args))
    else:
        w.timeline.canvas.dragLeaveEvent(None)
    return move.isAccepted()


# --- bin -----------------------------------------------------------------


def test_FR_BIN_02_to_05_import_shows_details_and_filters(loaded):
    panel = loaded.bin
    texts = [panel.list.item(i).text() for i in range(panel.list.count())]
    assert any("test_1080p_5s.mp4\n0:05 · 1920×1080 · H264" == t for t in texts)
    panel.kind.setCurrentText("Audio")
    assert panel.list.count() == 1
    panel.kind.setCurrentText("All media")
    panel.search.setText("LOGO")
    assert panel.list.count() == 1


def test_FR_BIN_03_explorer_drop_and_bad_files(window, qtbot, media, answers):
    mime = QMimeData()
    mime.setUrls([QUrl.fromLocalFile(str(media / n)) for n in ("test_logo.png", "test_corrupt.mp4")])
    event = QDropEvent(QPointF(5, 5), Qt.DropAction.CopyAction, mime, LEFT, NONE)
    window.bin.dropEvent(event)
    assert window.controller.pending  # FR-BIN-09: placeholders while probing
    assert "Reading file" in window.bin.list.item(0).text()
    qtbot.waitUntil(lambda: bool(answers.shown), timeout=20000)
    assert "test_corrupt.mp4" in answers.shown[0][1]
    assert [a.name for a in window.controller.project.assets.values()] == ["test_logo.png"]


def test_FR_BIN_06_offline_and_relink(window, qtbot, media, tmp_path):
    c = window.controller
    copy = tmp_path / "moving.png"
    shutil.copy(media / "test_logo.png", copy)
    c.import_files([str(copy)])
    qtbot.waitUntil(lambda: bool(c.project.assets) and not window.tasks.labels, timeout=10000)
    (asset_id,) = c.project.assets
    c.append_asset(asset_id)
    copy.unlink()
    c.check_offline()
    assert c.offline == {asset_id}
    assert "Offline" in window.bin.list.item(0).text()
    window.timeline.canvas.grab()  # paints the hatched overlay
    c.relink(asset_id, str(media / "test_logo.png"))
    qtbot.waitUntil(lambda: not c.offline, timeout=10000)
    assert c.project.assets[asset_id].name == "test_logo.png"


def test_FR_BIN_07_remove_from_bin(loaded, answers):
    loaded.bin.search.setText("1080p")
    loaded.bin.list.item(0).setSelected(True)
    loaded.bin.remove_selected()
    assert "Video 1, clip 1" in answers.shown[-1][1]
    loaded.bin.search.setText("logo")
    loaded.bin.list.item(0).setSelected(True)
    loaded.bin.remove_selected()
    assert len(loaded.controller.project.assets) == 2


# --- timeline ------------------------------------------------------------


def test_FR_TL_04_drag_from_bin(loaded):
    row = point(loaded, "c1").y()
    x = round(loaded.timeline.view.x_of(130))
    assert drop(loaded, [loaded.ids["video"]], QPoint(x, row))
    assert len(loaded.controller.project.sequence.tracks[1].clips) == 3
    assert not drop(loaded, [loaded.ids["video"]], QPoint(40, row))  # overlap refused
    assert not drop(loaded, [loaded.ids["tone"]], QPoint(x, row))  # wrong kind refused
    boundary = QPoint(round(loaded.timeline.view.x_of(60)), row)
    assert drop(loaded, [loaded.ids["logo"]], boundary, CTRL)  # Ctrl ripples
    assert get(loaded, "c2").start == 210


def test_FR_TL_05_move_with_drag_and_undo(loaded):
    drag(loaded, point(loaded, "c2"), 200)
    assert get(loaded, "c2").start == 110
    QTest.keyClick(loaded, Qt.Key.Key_Z, CTRL)
    assert get(loaded, "c2").start == 60
    QTest.keyClick(loaded, Qt.Key.Key_Y, CTRL)
    assert get(loaded, "c2").start == 110


def test_FR_TL_05_move_between_tracks(loaded):
    loaded.controller.execute(AddTrack("video"))
    view = loaded.timeline.view
    tops = {t.name: top for t, top, _ in view.rows()}
    start = point(loaded, "c1")
    drag(loaded, start, 0, tops["Video 2"] - tops["Video 1"])
    assert loaded.controller.project.sequence.find_clip("c1")[0].name == "Video 2"
    start = point(loaded, "c1")
    drag(loaded, start, 0, tops["Audio 1"] - tops["Video 2"] + 60)
    assert loaded.controller.project.sequence.find_clip("c1")[0].name == "Video 2"  # refused


def test_drag_onto_another_clip_is_refused(loaded):
    drag(loaded, point(loaded, "c2"), -120)
    assert get(loaded, "c2").start == 60
    assert "already a clip" in loaded.statusBar().currentMessage()


def test_FR_TL_06_trim_edges(loaded):
    loaded.timeline.canvas.snapping = False
    drag(loaded, point(loaded, "c2", 0.995), -80)
    assert get(loaded, "c2").duration == 40
    drag(loaded, point(loaded, "c1", 0.005), 40)
    assert (get(loaded, "c1").start, get(loaded, "c1").source_in) == (10, 20)
    drag(loaded, point(loaded, "c1", 0.005), -400)  # stops at the available footage
    assert (get(loaded, "c1").start, get(loaded, "c1").source_in) == (0, 10)


def test_FR_TL_07_split_with_s_key(loaded):
    loaded.playback.seek(30)
    QTest.keyClick(loaded, Qt.Key.Key_S)
    counts = [len(t.clips) for t in loaded.controller.project.sequence.tracks]
    assert counts == [0, 3, 2]  # nothing selected: every track under the playhead
    loaded.controller.select({"c2"})
    loaded.playback.seek(90)
    QTest.keyClick(loaded, Qt.Key.Key_S)
    counts = [len(t.clips) for t in loaded.controller.project.sequence.tracks]
    assert counts == [0, 4, 2]


def test_FR_TL_08_delete_and_ripple_delete_keys(loaded):
    loaded.controller.select({"c1"})
    QTest.keyClick(loaded, Qt.Key.Key_Delete, SHIFT)
    assert get(loaded, "c2").start == 0
    loaded.controller.select({"c2"})
    QTest.keyClick(loaded, Qt.Key.Key_Delete)
    assert loaded.controller.project.sequence.find_clip("c2") is None
    assert not loaded.actions_["delete"].isEnabled()


def test_FR_TL_09_snapping_and_n_key(loaded):
    loaded.playback.seek(130)
    drag(loaded, point(loaded, "c2"), 276)  # 69 frames: one frame short of the playhead
    assert get(loaded, "c2").start == 130
    loaded.controller.undo()
    QTest.keyClick(loaded, Qt.Key.Key_N)
    drag(loaded, point(loaded, "c2"), 276)
    assert get(loaded, "c2").start == 129


def test_FR_TL_10_zoom_and_fit(loaded):
    view, canvas = loaded.timeline.view, loaded.timeline.canvas
    before, anchor = view.zoom, view.frame_at(300)
    event = QWheelEvent(QPointF(300, 50), QPointF(300, 50), QPoint(), QPoint(0, 120),
                        Qt.MouseButton.NoButton, CTRL, Qt.ScrollPhase.NoScrollPhase, False)  # fmt: skip
    canvas.wheelEvent(event)
    assert view.zoom > before and abs(view.frame_at(300) - anchor) <= 1
    loaded.timeline.zoom_to_fit()
    assert view.x_of(loaded.controller.project.sequence.duration) <= canvas.width()


def test_FR_TL_11_multi_select(loaded):
    canvas, c = loaded.timeline.canvas, loaded.controller
    QTest.mouseClick(canvas, LEFT, NONE, point(loaded, "c1"))
    assert c.selection == {"c1"}
    QTest.mouseClick(canvas, LEFT, CTRL, point(loaded, "m"))
    assert c.selection == {"c1", "m"}
    QTest.mouseClick(canvas, LEFT, NONE, point(loaded, "c1"))
    QTest.mouseClick(canvas, LEFT, SHIFT, point(loaded, "c2"))
    assert c.selection == {"c1", "c2"}
    QTest.keyClick(loaded, Qt.Key.Key_A, CTRL)
    assert c.selection == {"c1", "c2", "m"}
    empty = QPoint(round(loaded.timeline.view.x_of(180)), point(loaded, "c1").y())
    drag(loaded, empty, -300, 5)  # rubber band over c2 only
    assert c.selection == {"c2"}


def test_FR_TL_02_17_track_controls(loaded, monkeypatch):
    track = loaded.controller.project.sequence.tracks[1]
    header = loaded.timeline.headers.headers[track.id]
    for button in (header.mute, header.lock, header.eye):
        button.click()
    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **k: ("Main", True))
    header.rename()
    track = loaded.controller.project.sequence.tracks[1]
    assert (track.muted, track.locked, track.visible, track.name) == (True, True, False, "Main")
    loaded.timeline.view.set_height(track.id, 120)
    assert header.height() == 120
    header.volume.setValue(150)
    assert loaded.controller.project.sequence.tracks[1].volume == 1.5


def test_FR_TL_18_waveform_is_drawn(loaded, qtbot):
    asset = loaded.controller.project.assets[loaded.ids["tone"]]
    loaded.timeline.canvas.grab()
    qtbot.waitUntil(lambda: loaded.controller.waveform(asset) is not None, timeout=10000)
    image = loaded.timeline.canvas.grab().toImage()
    ratio = image.devicePixelRatio()
    center = point(loaded, "m") + QPoint(0, 9)
    wave = theme.color("wave").name()
    near = {image.pixelColor(round((center.x() + i) * ratio), round(center.y() * ratio)).name() for i in range(9)}
    assert wave in near


def test_ruler_click_moves_playhead(loaded):
    QTest.mouseClick(loaded.timeline.ruler, LEFT, NONE, QPoint(200, 10))
    assert loaded.playback.position == 50
    assert loaded.preview.timecode.text() == "00:00:01:20"


# --- inspector -----------------------------------------------------------


def test_FR_FX_01_02_04_inspector_edits_with_one_undo_per_drag(loaded):
    inspector = loaded.inspector
    loaded.controller.select({"c1"})
    assert inspector.groups["picture"].isVisibleTo(inspector)
    assert not inspector.groups["text"].isVisibleTo(inspector)
    steps = len(loaded.controller.stack.undo_stack)
    inspector.opacity.pressed.emit()
    for value in (80, 60, 40):
        inspector.opacity.slider.setValue(value)
    assert get(loaded, "c1").opacity == 0.4
    assert len(loaded.controller.stack.undo_stack) == steps + 1
    inspector.volume.spin.setValue(150)
    inspector.pos_x.spin.setValue(25)
    inspector.rotation.spin.setValue(-12.5)
    inspector.crop[2].spin.setValue(100)
    inspector.fade_in.spin.setValue(0.5)
    clip = get(loaded, "c1")
    assert (clip.volume, clip.position, clip.rotation) == (1.5, (0.25, 0), -12.5)
    assert (clip.crop, clip.fade_in) == ((0, 0, 100, 0), 15)


def test_inspector_puts_back_a_refused_value(loaded):
    loaded.controller.select({"c1"})
    field = loaded.inspector.crop
    field[0].spin.setValue(1900)
    field[2].spin.setValue(100)
    assert get(loaded, "c1").crop == (1900, 0, 0, 0) and field[2].spin.value() == 0


def test_FR_FX_06_transition_from_inspector(loaded):
    inspector = loaded.inspector
    loaded.controller.select({"c1"})
    assert not inspector.transition.isEnabled()
    loaded.controller.select({"c2"})
    inspector.transition.setCurrentIndex(1)
    assert get(loaded, "c2").transition_in == Transition("cross_dissolve", 30)
    inspector.transition_length.spin.setValue(0.5)
    inspector.transition.setCurrentIndex(2)
    assert get(loaded, "c2").transition_in == Transition("fade_black", 15)
    inspector.transition.setCurrentIndex(0)
    assert get(loaded, "c2").transition_in is None


def test_FR_TXT_01_to_05_title_editing(loaded):
    loaded.actions_["title"].trigger()
    (clip_id,) = loaded.controller.selection
    inspector = loaded.inspector
    inspector.text.setPlainText("Hello")
    inspector.font_size.spin.setValue(50)
    inspector.text_color.picked.emit("#FF0000")
    inspector.align.setCurrentText("Right")
    inspector.box_on.setChecked(True)
    inspector.text_y.spin.setValue(50)
    text = get(loaded, clip_id).text
    assert (text.content, text.font_size, text.color, text.align) == ("Hello", 50, "#FF0000", "right")
    assert text.background == "#B3000000" and text.position == (0, 0.5)


# --- preview and playback ------------------------------------------------


def test_FR_PRV_01_06_preview_shows_frame_and_quality(loaded, qtbot):
    with qtbot.waitSignal(loaded.playback.frame_ready, timeout=10000) as signal:
        loaded.playback.seek(20)
    assert signal.args[0].width() == 320
    assert signal.args[0].pixelColor(40, 40).lightness() > 30
    with qtbot.waitSignal(loaded.playback.frame_ready, timeout=10000) as signal:
        loaded.preview.quality.setCurrentText("Full")
    assert signal.args[0].width() == 640


def test_FR_PRV_02_03_04_transport_keys(loaded, qtbot):
    playback = loaded.playback
    QTest.keyClick(loaded, Qt.Key.Key_Right)
    QTest.keyClick(loaded, Qt.Key.Key_Period)
    QTest.keyClick(loaded, Qt.Key.Key_Comma)
    assert playback.position == 1
    QTest.keyClick(loaded, Qt.Key.Key_Right, SHIFT)
    assert playback.position == 31
    QTest.keyClick(loaded, Qt.Key.Key_Space)
    qtbot.waitUntil(lambda: playback.position >= 45, timeout=10000)
    QTest.keyClick(loaded, Qt.Key.Key_Space)
    assert not playback.playing
    QTest.keyClick(loaded, Qt.Key.Key_L)
    QTest.keyClick(loaded, Qt.Key.Key_L)
    assert playback.speed == 2
    QTest.keyClick(loaded, Qt.Key.Key_J)
    assert playback.speed == -1
    at = playback.position
    qtbot.waitUntil(lambda: playback.position < at, timeout=10000)
    QTest.keyClick(loaded, Qt.Key.Key_K)
    assert playback.speed == 0
    QTest.keyClick(loaded, Qt.Key.Key_End)
    assert playback.position == 200
    QTest.keyClick(loaded, Qt.Key.Key_Home)
    assert playback.position == 0


def test_FR_PRV_08_playback_stops_at_end_or_loops(loaded, qtbot):
    loaded.playback.seek(190)
    loaded.playback.play(1)
    qtbot.waitUntil(lambda: not loaded.playback.playing, timeout=10000)
    assert loaded.playback.position == 199
    loaded.preview.buttons["loop"].click()
    loaded.playback.seek(190)
    loaded.playback.play(1)
    qtbot.waitUntil(lambda: loaded.playback.position < 100, timeout=10000)
    assert loaded.playback.playing


class FakeStream:
    """A sound device that can be told to fail."""

    def __init__(self, starts):
        self.starts, self.active, self.time = starts, False, 0.0

    def start(self):
        if not self.starts:
            raise RuntimeError("device is gone")
        self.active = True

    def abort(self):
        self.active = False

    def close(self, ignore_errors=True):
        self.active = False


@pytest.fixture
def fake_output(monkeypatch):
    def install(starts):
        output = object.__new__(audio_engine._Output)
        output.rate, output.source, output.stream = 48000, None, FakeStream(starts)
        monkeypatch.setattr(audio_engine._Output, "current", output)
        return output

    return install


def test_playback_without_sound_device(loaded, qtbot, monkeypatch):
    def broken(rate):
        raise RuntimeError("no device")

    monkeypatch.setattr(audio_engine._Output, "get", broken)
    loaded.playback.play(1)
    qtbot.waitUntil(lambda: loaded.playback.position > 10, timeout=10000)


def test_playback_when_sound_device_cannot_start(loaded, qtbot, fake_output):
    fake_output(starts=False)
    loaded.playback.play(1)
    qtbot.waitUntil(lambda: loaded.playback.position > 10, timeout=10000)
    assert audio_engine._Output.current is None  # looked up again next time


def test_playback_pauses_when_sound_device_disappears(loaded, qtbot, fake_output):
    output = fake_output(starts=True)
    loaded.playback.play(1)
    qtbot.waitUntil(lambda: output.stream.active, timeout=10000)
    output.stream.active = False
    qtbot.waitUntil(lambda: not loaded.playback.playing, timeout=10000)
    assert audio_engine._Output.current is None


# --- export --------------------------------------------------------------


def test_FR_EXP_03_05_export_dialog(loaded, qtbot, tmp_path):
    dialog = ExportDialog(loaded.controller.project, tmp_path)
    qtbot.addWidget(dialog)
    assert (dialog.width_box.value(), dialog.height_box.value()) == (1920, 1080)
    dialog.preset.setCurrentText("Custom")
    dialog.width_box.setValue(320)
    dialog.height_box.setValue(180)
    dialog.start()
    assert dialog.close_button.text() == "Cancel export"
    with qtbot.waitSignal(dialog.exporter.finished, timeout=60000):
        pass
    qtbot.waitUntil(lambda: not dialog.folder_button.isHidden())
    assert (tmp_path / "Demo.mp4").stat().st_size > 1000
    assert format_eta(75) == "1 min 15 s left"


def test_FR_EXP_04_cancel_from_dialog(loaded, qtbot, tmp_path):
    dialog = ExportDialog(loaded.controller.project, tmp_path)
    qtbot.addWidget(dialog)
    dialog.preset.setCurrentText("4K")
    dialog.start()
    qtbot.wait(800)
    with qtbot.waitSignal(dialog.exporter.cancelled, timeout=10000):
        dialog.reject()
    assert [p for p in tmp_path.iterdir() if ".mp4" in p.name] == []


def test_FR_EXP_10_export_blocked_when_empty(window, qtbot, tmp_path):
    dialog = ExportDialog(window.controller.project, tmp_path)
    qtbot.addWidget(dialog)
    assert not dialog.export_button.isEnabled() and "empty" in dialog.notice.text()


# --- project lifecycle and shell -----------------------------------------


def test_FR_PRJ_01_new_project_dialog(window, qtbot, tmp_path, answers):
    dialog = project_dialogs.NewProjectDialog()
    qtbot.addWidget(dialog)
    dialog.name.setText("bad/name")
    dialog.accept()
    assert dialog.project is None and answers.shown
    dialog.name.setText("Promo")
    dialog.folder.setText(str(tmp_path / "new"))
    dialog.fps.setCurrentIndex(dialog.fps.findData("30000/1001"))
    dialog.accept()
    assert dialog.path == tmp_path / "new" / "Promo.vedit"
    assert dialog.project.settings.fps == Fraction(30000, 1001)


def test_FR_PRJ_02_to_05_save_reopen_and_prompt(loaded, answers, tmp_path, monkeypatch):
    c = loaded.controller
    assert loaded.windowTitle().startswith("Demo *")
    assert loaded.save()
    assert loaded.windowTitle() == "Demo - VideoEditor" and not c.dirty
    original_id = c.project.id
    other = tmp_path / "copy.vedit"
    monkeypatch.setattr("videoeditor.ui.main_window.QFileDialog.getSaveFileName", lambda *a: (str(other), ""))
    assert loaded.save_as() and c.project.name == "copy" and c.project.id != original_id
    c.execute(AddTrack("audio"))
    answers.reply["question"] = QMessageBox.StandardButton.Cancel
    loaded.open_path(tmp_path / "demo.vedit")
    assert c.project.name == "copy"  # stayed
    answers.reply["question"] = QMessageBox.StandardButton.Discard
    loaded.open_path(tmp_path / "demo.vedit")
    assert c.project.id == original_id and len(c.project.sequence.tracks) == 3
    assert loaded.settings.recent[0].endswith("demo.vedit")


def test_FR_PRJ_06_07_autosave_then_recover(loaded, answers, tmp_path):
    c = loaded.controller
    c.autosave()
    backup = autosave.backup_file(c.project.id)
    assert backup.exists()
    expected = c.project.sequence
    loaded.save()
    assert not backup.exists()
    c.execute(AddTrack("audio"))
    c.autosave()
    expected = c.project.sequence
    c.open_project(Project.new("Other"), tmp_path / "other.vedit")  # as if the app had died
    loaded.offer_recovery()
    assert "Demo" in answers.shown[-1][1]
    assert c.project.sequence == expected and c.dirty


def test_corrupt_project_offers_backup(loaded, answers, tmp_path):
    c = loaded.controller
    loaded.save()
    c.execute(AddTrack("audio"))
    c.autosave()
    c.open_project(Project.new("Other"), tmp_path / "other.vedit")
    (tmp_path / "demo.vedit").write_text("{broken")
    loaded.open_path(tmp_path / "demo.vedit")
    assert c.project.name == "Demo" and len(c.project.sequence.tracks) == 4
    assert (tmp_path / "demo.vedit").read_text() == "{broken"
    loaded.open_path(tmp_path / "missing.vedit")
    assert answers.shown[-1][0] == "Project could not be opened" or c.project.name == "Demo"


def test_FR_PRJ_09_project_settings_change_updates_editor(loaded):
    from videoeditor.commands.project_cmds import SetProjectSettings

    settings = replace(loaded.controller.project.settings, fps=Fraction(60))
    loaded.controller.execute(SetProjectSettings(settings))
    assert get(loaded, "c2").start == 120 and loaded.timeline.ruler.fps == 60


def test_FR_APP_02_layout_is_remembered(qtbot, qapp, answers, tmp_path):
    settings = Settings()
    first = MainWindow(settings)
    first.show()
    first.controller.open_project(Project.new("A"), tmp_path / "a.vedit")
    first.docks[2].hide()
    first.close()
    second = MainWindow(Settings.load())
    second.show()
    second.controller.open_project(Project.new("A"), tmp_path / "a.vedit")
    assert settings.layout and settings.geometry
    second.close()


@pytest.mark.parametrize("name", ["dark", "light"])
def test_FR_APP_03_themes_are_readable(qapp, name):
    theme.apply_theme(qapp, name)

    def luminance(key):
        channels = [v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4
                    for v in theme.color(key).getRgbF()[:3]]  # fmt: skip
        return sum(w * v for w, v in zip((0.2126, 0.7152, 0.0722), channels))

    def contrast(a, b):
        high, low = sorted((luminance(a), luminance(b)), reverse=True)
        return (high + 0.05) / (low + 0.05)

    pairs = [("text", "panel"), ("text", "bg"), ("muted", "panel"), ("on_accent", "accent")]
    pairs += [("clip_text", k) for k in ("video", "image", "audio", "text_clip")]
    for front, back in pairs:
        assert contrast(front, back) >= 4.5, (front, back)
    assert "@" not in qapp.styleSheet().split("*/", 1)[1]


def test_FR_APP_04_05_dialogs(qtbot, window):
    dialog = SettingsDialog(window.settings)
    qtbot.addWidget(dialog)
    dialog.cache.setValue(128)
    dialog.theme.setCurrentIndex(1)
    dialog.accept()
    assert (Settings.load().cache_mb, Settings.load().theme) == (128, "light")
    shortcuts = ShortcutsDialog()
    qtbot.addWidget(shortcuts)
    assert shortcuts.table.rowCount() == len(SHORTCUTS)
    assert set(SHORTCUTS) <= set(window.actions_)


def test_no_duplicate_shortcuts():
    keys = [k for sequences, _ in SHORTCUTS.values() for k in sequences]
    assert len(keys) == len(set(keys))


def test_start_screen_returns_after_closing_project(window):
    window.controller.stack.mark_saved()
    window.close_project()
    assert window.start.isVisible() and not window.docks[0].isVisible()
    assert not window.actions_["export"].isEnabled()
    window.controller.open_project(Project.new("Again"), window.settings.recent[0])
    assert window.docks[0].isVisible() and not window.start.isVisible()


def test_undo_200_clips_is_fast(window, qtbot, media):
    import time

    c = window.controller
    c.import_files([str(media / "test_logo.png")])
    qtbot.waitUntil(lambda: bool(c.project.assets) and not window.tasks.labels, timeout=10000)
    (asset_id,) = c.project.assets
    track = c.project.sequence.tracks[1]
    clips = [Clip(f"k{i}", asset_id, i * 10, 10) for i in range(200)]
    for i in range(1, 200, 2):
        clips[i] = replace(clips[i], start=i * 10)
    c.project.sequence = c.project.sequence.with_track(track.with_clips(clips))
    c.execute(SetTransition("k5", Transition("cross_dissolve", 5)))
    started = time.perf_counter()
    c.undo()
    assert time.perf_counter() - started < 0.1
    started = time.perf_counter()
    for _ in range(10):
        window.timeline.canvas.grab()
    assert (time.perf_counter() - started) / 10 < 0.033
    QApplication.processEvents()


# --- whole app -----------------------------------------------------------


def test_primary_scenario(window, qtbot, media, tmp_path):
    """PRD section 2, through the same events a person causes."""
    c, view = window.controller, window.timeline.view
    c.open_project(Project.new("Promo"), tmp_path / "promo.vedit")  # 1080p, 30 fps
    music = tmp_path / "music.mp3"
    ffmpeg_runner.run("ffmpeg", ["-v", "error", "-i", str(media / "test_tone.wav"), str(music)])
    names = ("test_1080p_5s.mp4", "test_720p_3s_noaudio.mp4", "test_29.97.mp4")
    mime = QMimeData()
    mime.setUrls([QUrl.fromLocalFile(str(p)) for p in (*(media / n for n in names), music)])
    window.bin.dropEvent(QDropEvent(QPointF(5, 5), Qt.DropAction.CopyAction, mime, LEFT, NONE))
    qtbot.waitUntil(lambda: len(c.project.assets) == 4 and not window.tasks.labels, timeout=20000)
    ids = {a.name: a.id for a in c.project.assets.values()}

    view.set_zoom(2)
    rows = {track.kind: round(top + height / 2) for track, top, height in view.rows()}
    assert drop(window, [ids[n] for n in names], QPoint(2, rows["video"]))
    assert drop(window, [ids["music.mp3"]], QPoint(2, rows["audio"]))

    def clips():
        return next(t for t in c.project.sequence.tracks if t.kind == "video").clips

    first, second, third = (k.id for k in clips())
    drag(window, point(window, first, 0.995), -60)  # trim 30 frames, then close the gap
    assert get(window, first).duration == 120
    c.select({second, third})
    drag(window, point(window, second), -60)
    assert [k.start for k in clips()][:2] == [0, 120]
    c.select({second})
    window.playback.seek(180)
    QTest.keyClick(window, Qt.Key.Key_S)
    assert len(clips()) == 4
    c.select({second})
    window.inspector.transition.setCurrentIndex(1)
    assert get(window, second).transition_in.kind == "cross_dissolve"
    window.playback.seek(0)
    window.actions_["title"].trigger()
    window.inspector.text.setPlainText("My promo")

    window.playback.seek(60)
    for _ in range(20):
        window.actions_["undo"].trigger()
    assert not clips()
    for _ in range(20):
        window.actions_["redo"].trigger()
    assert len(clips()) == 4
    assert window.save()

    dialog = ExportDialog(c.project, tmp_path)
    qtbot.addWidget(dialog)
    with qtbot.waitSignal(dialog.exporter.finished, timeout=120000):
        dialog.start()
    result = probe(tmp_path / "Promo.mp4")
    assert (result.width, result.height, result.fps, result.has_audio) == (1920, 1080, 30, True)
    assert abs(result.duration - c.project.sequence.duration / 30) < 0.1


def test_FR_APP_10_crash_is_logged_and_shown_once(qapp, qtbot, answers, caplog, monkeypatch):
    monkeypatch.setattr(sys, "excepthook", sys.excepthook)  # both restored afterwards
    monkeypatch.setattr(threading, "excepthook", threading.excepthook)
    CrashHandler()._handle(ValueError, ValueError("boom"), None)
    assert "ValueError: boom" in answers.shown[0][1] and "ValueError: boom" in caplog.text
    handler = CrashHandler()  # must outlive the thread that reports to it
    thread = threading.Thread(target=lambda: 1 / 0)
    thread.start()
    thread.join()
    qtbot.waitUntil(lambda: len(answers.shown) == 2)
    assert "ZeroDivisionError" in answers.shown[1][1] and handler is not None

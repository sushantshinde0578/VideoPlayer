from dataclasses import replace
from fractions import Fraction

import pytest

from videoeditor.commands.base import CommandStack
from videoeditor.commands.project_cmds import AddAsset, RelinkAsset, RemoveAsset, SetProjectSettings
from videoeditor.commands.property_cmds import SetClipProperties, SetTrackProperties
from videoeditor.commands.timeline_cmds import (
    AddTrack, DeleteClips, InsertClip, MoveClips, RemoveTrack, SetTransition, SplitClips, TrimClip,
    trim_limits,
)  # fmt: skip
from videoeditor.domain.effects import TextProps
from videoeditor.domain.model import Asset, Clip
from videoeditor.domain.transitions import Transition
from videoeditor.domain.validation import ValidationError
from videoeditor.services.project_storage import project_to_dict


def starts(project, track=1):
    return [(c.start, c.duration) for c in project.sequence.tracks[track].clips]


def clip(project, clip_id):
    return project.sequence.find_clip(clip_id)[1]


COMMANDS = {
    "insert": lambda p: InsertClip("V", Clip("new", "vid", 400, 10)),
    "insert_ripple": lambda p: InsertClip("V", Clip("new", "vid", 100, 10), ripple=True),
    "move": lambda p: MoveClips(["c3"], 25),
    "move_track": lambda p: MoveClips(["c1"], 0, "V2"),
    "trim": lambda p: TrimClip("c1", "end", -5),
    "split": lambda p: SplitClips(["c1", "m1"], 20),
    "delete": lambda p: DeleteClips(["c1"]),
    "ripple_delete": lambda p: DeleteClips(["c1", "c2"], ripple=True),
    "transition": lambda p: SetTransition("c2", Transition("cross_dissolve", 10)),
    "add_track": lambda p: AddTrack("video"),
    "remove_track": lambda p: RemoveTrack("V2"),
    "clip_props": lambda p: SetClipProperties("c1", opacity=0.5, crop=(1, 2, 3, 4)),
    "track_props": lambda p: SetTrackProperties("V", name="Main", muted=True),
    "add_asset": lambda p: AddAsset(Asset("z", "z.png", "image")),
    "remove_asset": lambda p: RemoveAsset("unused"),
    "relink": lambda p: RelinkAsset("vid", replace(p.assets["vid"], id="other", path="D:/new.mp4")),
    "settings": lambda p: SetProjectSettings(replace(p.settings, fps=Fraction(25), width=1280)),
}


@pytest.mark.parametrize("name", COMMANDS)
def test_FR_TL_12_do_undo_redo_restores_exact_state(project, name):
    stack = CommandStack(project)
    before = project_to_dict(project)
    stack.execute(COMMANDS[name](project))
    after = project_to_dict(project)
    assert after != before
    stack.undo()
    assert project_to_dict(project) == before
    stack.redo()
    assert project_to_dict(project) == after


def test_FR_TL_04_insert_refuses_overlap_and_leaves_project_unchanged(project):
    before = project_to_dict(project)
    with pytest.raises(ValidationError, match="already a clip"):
        CommandStack(project).execute(InsertClip("V", Clip("n", "vid", 90, 20)))
    assert project_to_dict(project) == before


def test_FR_TL_04_ripple_insert_shifts_later_clips_only_as_needed(project):
    InsertClip("V", Clip("n", "vid", 100, 30), ripple=True).do(project)
    assert starts(project) == [(0, 100), (100, 30), (130, 100), (280, 50)]
    with pytest.raises(ValidationError):
        InsertClip("V", Clip("n2", "vid", 50, 30), ripple=True).do(project)


def test_FR_TL_05_move_refuses_overlap_negative_time_and_wrong_track(project):
    for command in (
        MoveClips(["c1"], 10),
        MoveClips(["c1"], -1),
        MoveClips(["c1"], 0, "A"),
        MoveClips(["m1"], 0, "V2"),
        MoveClips(["c1", "c2"], 0, "V2"),
        MoveClips(["gone"], 1),
    ):
        with pytest.raises(ValidationError):
            command.do(project)


def test_FR_TL_05_group_move_keeps_spacing(project):
    MoveClips(["c1", "c2", "c3", "m1"], 40).do(project)
    assert starts(project) == [(40, 100), (140, 100), (290, 50)]


def test_FR_TL_06_trim_start_adjusts_source_and_respects_limits(project):
    TrimClip("c1", "start", 10).do(project)
    assert (clip(project, "c1").start, clip(project, "c1").source_in) == (10, 30)
    track, c = project.sequence.find_clip("c1")
    assert trim_limits(project, track, c, "start") == (-10, 89)
    track, c = project.sequence.find_clip("c3")
    assert trim_limits(project, track, c, "end") == (-49, 230)
    with pytest.raises(ValidationError, match="no more footage"):
        TrimClip("c3", "end", 231).do(project)
    with pytest.raises(ValidationError):
        TrimClip("c1", "end", -90).do(project)


def test_FR_TL_06_image_can_be_extended_freely(project):
    InsertClip("V2", Clip("i", "img", 100, 10)).do(project)
    TrimClip("i", "start", -50).do(project)
    TrimClip("i", "end", 5000).do(project)
    assert (clip(project, "i").start, clip(project, "i").duration) == (50, 5060)


def test_FR_TL_07_split_at_playhead_creates_two_clips(project):
    SetClipProperties("c1", fade_in=10, fade_out=12).do(project)
    SplitClips(["c1"], 40).do(project)
    left, right = project.sequence.tracks[1].clips[:2]
    assert (left.start, left.duration, left.source_in) == (0, 40, 20)
    assert (right.start, right.duration, right.source_in) == (40, 60, 60)
    assert (left.fade_in, left.fade_out, right.fade_in, right.fade_out) == (10, 0, 0, 12)
    with pytest.raises(ValidationError, match="playhead"):
        SplitClips(["c1"], 0).do(project)


def test_FR_TL_08_delete_leaves_gap_and_ripple_closes_it(project):
    DeleteClips(["c1"]).do(project)
    assert starts(project) == [(100, 100), (250, 50)]
    DeleteClips(["c2"], ripple=True).do(project)
    assert starts(project) == [(150, 50)]
    with pytest.raises(ValidationError):
        DeleteClips([]).do(project)


def test_FR_TL_02_locked_track_refuses_edits(project):
    SetTrackProperties("V", locked=True).do(project)
    for command in (DeleteClips(["c1"]), MoveClips(["c1"], 0, "V2"), RemoveTrack("V")):
        with pytest.raises(ValidationError, match="locked"):
            command.do(project)
    SetTrackProperties("V", name="Still renamable").do(project)
    with pytest.raises(ValidationError):
        SetTrackProperties("V", name=" ").do(project)


def test_FR_TL_01_added_tracks_get_unique_names_and_sensible_positions(project):
    for kind in ("video", "audio", "text"):
        AddTrack(kind).do(project)
    kinds = [t.kind for t in project.sequence.tracks]
    assert kinds == ["text", "video", "video", "video", "audio", "audio"][: len(kinds)]
    assert len({t.name for t in project.sequence.tracks}) == len(kinds)


def test_FR_TL_03_only_empty_tracks_can_be_deleted(project):
    with pytest.raises(ValidationError, match="not empty"):
        RemoveTrack("V").do(project)


def test_FR_FX_06_transition_rules(project):
    with pytest.raises(ValidationError, match="directly before"):
        SetTransition("c3", Transition("cross_dissolve", 10)).do(project)
    with pytest.raises(ValidationError, match="video tracks"):
        SetTransition("m1", Transition("cross_dissolve", 10)).do(project)
    SetTransition("c2", Transition("cross_dissolve", 500)).do(project)
    assert clip(project, "c2").transition_in.duration == 100  # clamped to the clips
    TrimClip("c2", "end", -70).do(project)
    assert clip(project, "c2").transition_in.duration == 30
    MoveClips(["c2"], 5).do(project)
    assert clip(project, "c2").transition_in is None


def test_FR_FX_02_to_05_properties_are_validated(project):
    for bad in (
        {"volume": 2.1}, {"opacity": -0.1}, {"scale": 0}, {"crop": (960, 0, 960, 0)},
        {"crop": (-1, 0, 0, 0)}, {"fade_in": 101}, {"text": TextProps(color="red")},
    ):  # fmt: skip
        with pytest.raises(ValidationError):
            SetClipProperties("c1", **bad).do(project)
    with pytest.raises(ValueError):
        SetClipProperties("c1", start=5)
    with pytest.raises(ValueError):
        TrimClip("c1", "middle", 1)


def test_FR_BIN_07_used_asset_cannot_be_removed(project):
    with pytest.raises(ValidationError, match="Video 1, clip 2"):
        RemoveAsset("vid").do(project)


def test_FR_BIN_06_relink_rejects_wrong_kind_or_too_short(project):
    with pytest.raises(ValidationError, match="type video"):
        RelinkAsset("vid", Asset("x", "a.wav", "audio")).do(project)
    with pytest.raises(ValidationError, match="does not fit"):
        RelinkAsset("vid", replace(project.assets["vid"], duration=Fraction(1))).do(project)


def test_FR_PRJ_09_fps_change_keeps_real_time_positions(project):
    SetTransition("c2", Transition("cross_dissolve", 12)).do(project)
    SetProjectSettings(replace(project.settings, fps=Fraction(60))).do(project)
    assert starts(project) == [(0, 200), (200, 200), (500, 100)]
    assert clip(project, "c2").transition_in.duration == 24
    for bad in ({"width": 1921}, {"height": 2}, {"fps": Fraction(500)}):
        with pytest.raises(ValidationError):
            SetProjectSettings(replace(project.settings, **bad)).do(project)


@pytest.mark.parametrize("fps", ["24000/1001", "24", "25", "30000/1001", "50", "60"])
def test_fps_change_never_breaks_invariants(project, fps):
    SetProjectSettings(replace(project.settings, fps=Fraction(fps))).do(project)


def test_drag_changes_coalesce_into_one_undo_step(project):
    stack = CommandStack(project)
    for value in (0.9, 0.7, 0.5):
        stack.execute(SetClipProperties("c1", gesture=1, opacity=value))
    stack.execute(SetClipProperties("c1", gesture=2, opacity=0.4))
    assert len(stack.undo_stack) == 2
    stack.undo()
    assert clip(project, "c1").opacity == 0.5
    stack.undo()
    assert clip(project, "c1").opacity == 1.0
    stack.redo()
    assert clip(project, "c1").opacity == 0.5


def test_stack_limit_redo_clearing_and_no_op_edits(project):
    stack = CommandStack(project, limit=5)
    assert stack.undo() is None and stack.redo() is None
    stack.execute(SetClipProperties("c1", opacity=1.0))
    assert not stack.undo_stack  # nothing changed, nothing to undo
    for i in range(8):
        stack.execute(SetClipProperties("c1", opacity=i / 10))
    assert len(stack.undo_stack) == 5
    while stack.undo():
        pass
    assert stack.dirty  # the saved state fell off the end of the history
    stack.execute(AddTrack("video"))
    assert not stack.redo_stack


def test_FR_PRJ_05_dirty_flag_follows_saved_state(project):
    stack = CommandStack(project)
    assert not stack.dirty
    stack.execute(SetClipProperties("c1", gesture=1, opacity=0.5))
    assert stack.dirty
    stack.mark_saved()
    stack.execute(SetClipProperties("c1", gesture=1, opacity=0.4))
    assert stack.dirty and len(stack.undo_stack) == 2  # never merged into the saved step
    stack.undo()
    assert not stack.dirty
    stack.undo()
    assert stack.dirty
    stack.execute(AddTrack("audio"))  # saved state was on the redo branch
    stack.undo()
    assert stack.dirty
    stack.mark_saved()
    stack.mark_unsaved()
    assert stack.dirty

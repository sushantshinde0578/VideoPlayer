import json
import os
import subprocess
import sys
from dataclasses import replace
from fractions import Fraction
from pathlib import Path

import pytest

from videoeditor.commands.timeline_cmds import SetTransition
from videoeditor.commands.property_cmds import SetClipProperties, SetTrackProperties
from videoeditor.domain.effects import Keyframe, TextProps
from videoeditor.domain.model import Clip, Sequence, Track
from videoeditor.domain.plan import audio_pieces, fade_alpha, visual_segments
from videoeditor.domain.time import format_timecode, parse_fps, rescale_frames, whole_frames
from videoeditor.domain.transitions import TRANSITION_LABELS, Transition, blend_weights
from videoeditor.domain.validation import ValidationError, validate_project
from videoeditor.services import project_storage as storage

NTSC = Fraction(30000, 1001)


def test_domain_imports_without_qt():
    code = (
        "import sys\n"
        "for m in ('PySide6','numpy','sounddevice','PIL'): sys.modules[m]=None\n"
        "import videoeditor.domain.model, videoeditor.domain.plan, videoeditor.domain.validation\n"
        "import videoeditor.commands.timeline_cmds, videoeditor.commands.project_cmds\n"
        "assert not any('services' in m for m in sys.modules if m.startswith('videoeditor'))\n"
    )
    env = os.environ | {"PYTHONPATH": str(Path(storage.__file__).parents[2])}
    subprocess.run([sys.executable, "-c", code], check=True, env=env)


def test_FR_PRV_05_timecode():
    assert format_timecode(0, Fraction(30)) == "00:00:00:00"
    assert format_timecode(30 * 3661 + 7, Fraction(30)) == "01:01:01:07"
    assert format_timecode(30, NTSC) == "00:00:01:00"
    assert format_timecode(-1, Fraction(25)) == "-00:00:00:01"


def test_rational_time():
    assert whole_frames(Fraction("3.003"), NTSC) == 90
    assert whole_frames(Fraction("4.9999"), Fraction(30)) == 150  # container rounding
    assert whole_frames(Fraction("0.001"), Fraction(30)) == 1
    assert rescale_frames(100, Fraction(25), Fraction(30)) == 120
    with pytest.raises(ValueError):
        parse_fps(0)


@pytest.mark.parametrize("kind", TRANSITION_LABELS)
def test_FR_FX_07_blend_weights(kind):
    assert blend_weights(kind, 0, 20) == pytest.approx((1, 0, 0))
    for i in range(20):
        weights = blend_weights(kind, i, 20)
        assert sum(weights) == pytest.approx(1) and min(weights) >= 0
    middle = blend_weights(kind, 10, 20)
    assert middle == pytest.approx((0.5, 0, 0.5)) if kind == "cross_dissolve" else middle[1] > 0.6


def test_visual_plan_splits_transitions_and_orders_back_to_front(project):
    SetTransition("c2", Transition("cross_dissolve", 10)).do(project)
    v2 = project.sequence.track("V2").with_clips([Clip("logo", "img", 0, 50)])
    project.sequence = project.sequence.with_track(v2)
    plan = visual_segments(project)
    assert [(s.clip.id, s.start, s.end, s.outgoing and s.outgoing.id) for s in plan] == [
        ("c1", 0, 100, None), ("c2", 100, 110, "c1"), ("c2", 110, 200, None),
        ("c3", 250, 300, None), ("logo", 0, 50, None),
    ]  # fmt: skip
    SetTrackProperties("V", visible=False).do(project)
    assert [s.clip.id for s in visual_segments(project)] == ["logo"]


def test_FR_AUD_02_audio_plan(project):
    SetTransition("c2", Transition("cross_dissolve", 10)).do(project)
    SetClipProperties("c1", volume=0.5, fade_out=20).do(project)
    SetTrackProperties("V", volume=1.5).do(project)
    first, second, *_ = audio_pieces(project)
    assert first.gain == 0.75 and first.end == 110  # plays on under the dissolve
    assert first.fades == (("out", 80, 20), ("out", 100, 10))
    assert second.fades == (("in", 0, 10),)
    SetTrackProperties("V", muted=True).do(project)  # FR-AUD-03
    assert [p.asset_id for p in audio_pieces(project)] == ["mus"]


def test_FR_FX_03_fade_alpha():
    c = Clip("x", "a", 0, 100, fade_in=10, fade_out=20)
    assert [fade_alpha(c, f) for f in (0, 5, 10, 80, 90, 100)] == [0, 0.5, 1, 1, 0.5, 0]


def test_validation_catches_broken_files(project):
    track = project.sequence.track("V")
    for clips in (
        (Clip("a", "vid", 0, 10), Clip("b", "vid", 5, 10)),
        (Clip("a", "nope", 0, 10),),
        (Clip("a", "vid", 0, 0),),
        (Clip("a", "vid", 0, 10, transition_in=Transition("cross_dissolve", 2)),),
        (Clip("a", "vid", 0, 10, keyframes={"opacity": (Keyframe(3, 1), Keyframe(3, 0))}),),
        (Clip("a", "vid", 0, 10), Clip("a", "vid", 20, 10)),
        (Clip("a", "vid", 0, 10), Clip("b", "vid", 10, 10, transition_in=Transition("wipe", 2))),
        (Clip("a", "vid", 0, 10),
         Clip("b", "vid", 10, 10, transition_in=Transition("cross_dissolve", 11))),
    ):  # fmt: skip
        project.sequence = Sequence((replace(track, clips=clips),))
        with pytest.raises(ValidationError):
            validate_project(project)


def test_FR_PRJ_02_project_round_trip(project, tmp_path):
    text = Clip("t", None, 0, 30, text=TextProps("Héllo\nworld", background="#80112233"),
                keyframes={"opacity": (Keyframe(0, 0.0), Keyframe(10, 1.0, "ease_in"))})  # fmt: skip
    project.sequence = Sequence((Track("T", "text", "T", clips=(text,)), *project.sequence.tracks))
    project.settings = replace(project.settings, fps=NTSC)
    SetTransition("c2", Transition("fade_white", 7)).do(project)
    path = tmp_path / "p.vedit"
    storage.save_project(project, path)
    loaded = storage.load_project(path)
    assert (loaded.id, loaded.settings, loaded.sequence) == (project.id, project.settings, project.sequence)
    assert {k: replace(a, relative_hint="") for k, a in loaded.assets.items()} == project.assets
    assert [p.name for p in tmp_path.iterdir()] == ["p.vedit"]  # no temp files left


def test_FR_PRJ_02_bad_files_are_reported(project, tmp_path):
    path = tmp_path / "bad.vedit"
    for content in ("", "{", "[]", "{}", '{"schema_version": 1, "id": "x"}', '{"schema_version": "x"}'):
        path.write_text(content)
        with pytest.raises(storage.ProjectFileError):
            storage.load_project(path)
        assert path.read_text() == content
    with pytest.raises(storage.ProjectFileError):
        storage.load_project(tmp_path / "missing.vedit")


def test_FR_PRJ_08_newer_schema_refused_and_older_migrated(project, tmp_path, monkeypatch):
    path = tmp_path / "p.vedit"
    storage.save_project(project, path)
    data = json.loads(path.read_text(encoding="utf-8"))
    path.write_text(json.dumps(data | {"schema_version": 99}))
    with pytest.raises(storage.ProjectTooNewError):
        storage.load_project(path)
    monkeypatch.setitem(storage.MIGRATIONS, 0, lambda d: d | {"schema_version": 1, "name": "Migrated"})
    path.write_text(json.dumps(data | {"schema_version": 0}))
    assert storage.load_project(path).name == "Migrated"


def test_failed_save_keeps_original(project, tmp_path, monkeypatch):
    path = tmp_path / "p.vedit"
    storage.save_project(project, path)
    original = path.read_bytes()

    def boom(*_):
        raise OSError("disk full")

    monkeypatch.setattr(storage.os, "replace", boom)
    with pytest.raises(OSError):
        storage.save_project(project, path)
    assert path.read_bytes() == original and len(list(tmp_path.iterdir())) == 1


def test_FR_BIN_06_media_moved_with_project_is_found(project, tmp_path):
    old, new = tmp_path / "old", tmp_path / "new"
    old.mkdir()
    (old / "a.mp4").write_bytes(b"x")
    project.assets["vid"] = replace(project.assets["vid"], path=str(old / "a.mp4"))
    storage.save_project(project, old / "p.vedit")
    old.rename(new)
    assert storage.load_project(new / "p.vedit").assets["vid"].path == str(new / "a.mp4")

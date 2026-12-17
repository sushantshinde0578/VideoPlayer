"""Exports reference timelines, checks them with ffprobe, and compares them with the preview."""

import json
import threading
import time
from dataclasses import replace
from fractions import Fraction

import numpy as np
import pytest

from videoeditor.domain.effects import TextProps
from videoeditor.domain.model import Clip
from videoeditor.domain.transitions import Transition
from videoeditor.services import export as ex
from videoeditor.services import ffmpeg_runner
from videoeditor.services.compositor import Compositor
from videoeditor.services.frame_cache import FrameCache, FrameProvider

SIZE = (640, 360)


def run_export(project, tmp_path, **changes):
    s = project.settings
    settings = ex.ExportSettings(str(tmp_path / "out.mp4"), s.width, s.height, s.fps, crf=8)
    settings = replace(settings, **changes)
    seen = []
    ex.export(project, settings, seen.append)
    assert seen[-1] == 1
    assert [p.name for p in tmp_path.iterdir() if "partial" in p.name] == []
    return settings.path


def inspect(path):
    out = ffmpeg_runner.run("ffprobe", ["-v", "error", "-of", "json", "-count_frames",
                                        "-show_streams", "-show_format", path])  # fmt: skip
    data = json.loads(out)
    video = next(s for s in data["streams"] if s["codec_type"] == "video")
    audio = next(s for s in data["streams"] if s["codec_type"] == "audio")
    return video, audio, float(data["format"]["duration"])


def exported_frames(path, size=SIZE):
    raw = ffmpeg_runner.run("ffmpeg", ["-v", "error", "-i", path, "-f", "rawvideo", "-vf",
                                       "scale=in_color_matrix=bt709", "-pix_fmt", "bgr24", "pipe:1"])  # fmt: skip
    return np.frombuffer(raw, np.uint8).reshape(-1, size[1], size[0], 3).astype(int)


def preview_frame(project, frame, size=SIZE):
    compositor = Compositor(FrameProvider(FrameCache()))
    image = compositor.render(project, frame, size)
    compositor.provider.close()
    pixels = np.frombuffer(image.constBits(), np.uint8).reshape(size[1], image.bytesPerLine() // 4, 4)
    return pixels[:, : size[0], :3].astype(int)


def audio_level(path, start, length):
    raw = ffmpeg_runner.run("ffmpeg", ["-v", "error", "-ss", str(start), "-t", str(length), "-i", path,
                                       "-vn", "-f", "f32le", "pipe:1"])  # fmt: skip
    samples = np.frombuffer(raw, np.float32)
    return float(np.sqrt(np.mean(samples**2)))


def assert_matches_preview(project, frames, video, limit=4.0):
    for frame in frames:
        difference = np.abs(preview_frame(project, frame) - video[frame]).mean()
        assert difference < limit, f"frame {frame} differs from the preview by {difference:.1f}"


# --- reference timelines -------------------------------------------------


def test_timeline_1_cuts_gap_and_mixed_rates(make_project, tmp_path):
    clips = (
        Clip("a", "hd", 0, 45, source_in=30),
        Clip("b", "p25", 45, 45, source_in=45),
        Clip("c", "ntsc", 100, 20, source_in=10),
    )
    assets = {"hd": "test_1080p_5s.mp4", "p25": "test_720p_3s_noaudio.mp4", "ntsc": "test_29.97.mp4"}
    project = make_project(assets, ("video", clips))
    path = run_export(project, tmp_path)
    video, audio, duration = inspect(path)
    assert (video["codec_name"], video["pix_fmt"], audio["codec_name"]) == ("h264", "yuv420p", "aac")
    assert (video["width"], video["height"], video["r_frame_rate"]) == (640, 360, "30/1")
    assert int(video["nb_read_frames"]) == 120 and duration == pytest.approx(4, abs=0.05)
    frames = exported_frames(path)
    assert frames[95].max() < 8  # the gap is black
    assert_matches_preview(project, (0, 44, 45, 89, 100, 119), frames)
    assert audio_level(path, 0.2, 1) > 0.05 and audio_level(path, 2, 1.5) < 0.001


@pytest.mark.parametrize("kind", ["cross_dissolve", "fade_black", "fade_white"])
def test_timeline_2_FR_FX_06_07_transitions(make_project, tmp_path, kind):
    clips = (
        Clip("a", "ntsc", 0, 85, source_in=0),  # 5 spare frames, then the last one is held
        Clip("b", "p25", 85, 40, transition_in=Transition(kind, 20)),
    )
    project = make_project(
        {"p25": "test_720p_3s_noaudio.mp4", "ntsc": "test_29.97.mp4"}, ("video", clips)
    )
    path = run_export(project, tmp_path)
    frames = exported_frames(path)
    assert len(frames) == 125
    assert_matches_preview(project, (84, 85, 88, 90, 95, 100, 104, 105), frames)


def test_timeline_3_FR_FX_04_05_overlay_transform_crop_opacity(make_project, tmp_path):
    logo = Clip("l", "logo", 10, 40, position=(0.4, -0.3), scale=0.5, rotation=30, opacity=0.6)
    wipe = Clip("m", "logo", 50, 30, position=(-0.5, 0.2), scale=0.4,
                transition_in=Transition("cross_dissolve", 10))  # fmt: skip
    base = Clip("a", "hd", 0, 90, crop=(200, 100, 300, 50))
    project = make_project(
        {"hd": "test_1080p_5s.mp4", "logo": "test_logo.png"}, ("video", (logo, wipe)), ("video", (base,))
    )
    frames = exported_frames(run_export(project, tmp_path))
    assert_matches_preview(project, (5, 10, 30, 49, 50, 55, 59, 70, 85), frames)


def test_timeline_4_FR_TXT_titles_and_fades(make_project, tmp_path):
    title = Clip("t", None, 0, 60, fade_in=15, fade_out=15, text=TextProps(
        "Hello\nWörld: 100% 'ok'", font_size=48, color="#FFD000", background="#80204080",
        align="left", position=(-0.2, 0.3)))  # fmt: skip
    base = Clip("a", "p25", 0, 60, fade_in=20, fade_out=10)
    project = make_project({"p25": "test_720p_3s_noaudio.mp4"}, ("text", (title,)), ("video", (base,)))
    frames = exported_frames(run_export(project, tmp_path))
    assert_matches_preview(project, (0, 7, 15, 30, 48, 55, 59), frames)
    without = replace(project.sequence.tracks[0], visible=False)
    plain = project.snapshot()
    plain.sequence = project.sequence.with_track(without)
    assert np.abs(preview_frame(plain, 30) - frames[30]).mean() > 5  # the title is really there


def test_timeline_5_FR_AUD_audio_mix_volume_fades_mute(make_project, tmp_path):
    music = Clip("m", "tone", 30, 90, volume=2.0, fade_out=30)
    quiet = Clip("q", "tone", 0, 150)
    project = make_project({"tone": "test_tone.wav"}, ("audio", (music,)), ("audio", (quiet,)))
    muted = replace(project.sequence.tracks[1], muted=True)
    project.sequence = project.sequence.with_track(muted)
    path = run_export(project, tmp_path)
    assert inspect(path)[2] == pytest.approx(5, abs=0.05)
    assert audio_level(path, 0.1, 0.7) < 0.001
    assert audio_level(path, 1.5, 1) == pytest.approx(2 * 0.125 / 2, rel=0.05)
    assert audio_level(path, 3.8, 0.1) < 0.05


def test_timeline_6_rotated_4k_and_vfr_sources_at_ntsc_rate(make_project, tmp_path):
    clips = (
        Clip("a", "phone", 0, 30), Clip("b", "uhd", 30, 30), Clip("c", "vfr", 60, 30, source_in=20),
    )  # fmt: skip
    project = make_project(
        {"phone": "test_rotated_phone.mp4", "uhd": "test_4k_2s.mp4", "vfr": "test_vfr.mkv"},
        ("video", clips), fps="30000/1001",
    )  # fmt: skip
    path = run_export(project, tmp_path)
    video, _, _ = inspect(path)
    assert video["r_frame_rate"] == "30000/1001" and int(video["nb_read_frames"]) == 90
    frames = exported_frames(path)
    assert frames[10][:, :150].max() < 12  # upright phone video has black sides
    assert_matches_preview(project, (10, 40, 59, 70, 89), frames)


# --- settings, errors, cancel --------------------------------------------


def test_FR_EXP_01_02_presets_and_custom_settings(make_project, tmp_path):
    assert ex.preset_size(ex.PRESETS["1080p"], 1280, 720) == (1920, 1080)
    assert ex.preset_size(ex.PRESETS["4K"], 1080, 1920) == (2160, 3840)
    project = make_project({"logo": "test_logo.png"}, ("video", (Clip("a", "logo", 0, 30),)))
    path = run_export(project, tmp_path, width=320, height=240, fps=Fraction(25), max_bitrate_mbps=2)
    video, _, duration = inspect(path)
    assert (video["width"], video["height"], video["r_frame_rate"]) == (320, 240, "25/1")
    assert duration == pytest.approx(1, abs=0.05)


def test_FR_EXP_04_cancel_removes_partial_and_keeps_existing_file(make_project, tmp_path):
    project = make_project({"uhd": "test_4k_2s.mp4"}, ("video", (Clip("a", "uhd", 0, 60),)))
    target = tmp_path / "out.mp4"
    target.write_text("previous export")
    cancel = threading.Event()
    threading.Timer(1.0, cancel.set).start()
    started = time.time()
    with pytest.raises(ex.ExportCancelled):
        ex.export(project, ex.ExportSettings(str(target), 3840, 2160, Fraction(30), crf=10), cancel=cancel)
    assert time.time() - started < 8
    assert [p.name for p in tmp_path.iterdir()] == ["out.mp4"]
    assert target.read_text() == "previous export"


def test_FR_EXP_10_preflight(make_project, tmp_path):
    clips = tuple(Clip(f"c{i}", "logo", i, 1) for i in range(101))
    project = make_project({"logo": "test_logo.png"}, ("video", clips))
    errors, warnings = ex.preflight(project)
    assert not errors and "101 clips" in warnings[0]
    project.assets["logo"] = replace(project.assets["logo"], path=str(tmp_path / "gone.png"))
    assert "gone.png" in ex.preflight(project)[0][0]
    with pytest.raises(ex.ExportError, match="gone.png"):
        ex.export(project, ex.ExportSettings(str(tmp_path / "o.mp4"), 64, 64, Fraction(30)))
    empty = make_project({}, ("video", ()))
    assert "empty" in ex.preflight(empty)[0][0]


def test_export_failures_explain_themselves(make_project, media, tmp_path):
    project = make_project({"hd": "test_1080p_5s.mp4"}, ("video", (Clip("a", "hd", 0, 30),)))
    good = ex.ExportSettings(str(tmp_path / "o.mp4"), 64, 64, Fraction(30))
    for settings, reason in (
        (replace(good, path=str(tmp_path / "no" / "o.mp4")), "folder does not exist"),
        (replace(good, width=65), "even numbers"),
        (replace(good, path=project.assets["hd"].path), "Choose another name"),
    ):
        with pytest.raises(ex.ExportError, match=reason):
            ex.export(project, settings)
    project.assets["hd"] = replace(project.assets["hd"], path=str(media / "test_corrupt.mp4"))
    with pytest.raises(ex.ExportError, match="moov atom not found"):
        ex.export(project, good)
    assert list(tmp_path.iterdir()) == []
    assert "disk is full" in ex._explain("x\nNo space left on device", 1)

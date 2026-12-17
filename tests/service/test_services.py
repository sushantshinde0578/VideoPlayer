import logging
import os
import subprocess
import sys
import time
from dataclasses import replace
from fractions import Fraction
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from videoeditor.domain.model import Clip
from videoeditor.domain.transitions import Transition
from videoeditor.services import autosave, ffmpeg_runner, logger, thumbnails
from videoeditor.services.audio_engine import AudioMixer
from videoeditor.services.ffprobe import ProbeError, probe
from videoeditor.services.frame_cache import FrameCache, FrameProvider
from videoeditor.services.settings import Settings

FPS = Fraction(30)
TONE_PEAK = 0.125 / 2**0.5  # FFmpeg's 1/8 sine, lowered 3 dB when made stereo


@pytest.mark.parametrize(
    "name, kind, size, frames, audio",
    [
        ("test_1080p_5s.mp4", "video", (1920, 1080), 150, True),
        ("test_720p_3s_noaudio.mp4", "video", (1280, 720), 90, False),
        ("test_4k_2s.mp4", "video", (3840, 2160), 60, False),
        ("test_vfr.mkv", "video", (640, 360), None, False),
        ("test_29.97.mp4", "video", (640, 360), 90, False),
        ("test_tone.wav", "audio", (None, None), 300, True),
        ("test_logo.png", "image", (512, 512), None, False),
        ("test_rotated_phone.mp4", "video", (360, 640), 60, False),
    ],
)
def test_FR_BIN_01_probe_media(media, name, kind, size, frames, audio):
    asset = probe(media / name)
    assert (asset.kind, (asset.width, asset.height), asset.has_audio) == (kind, size, audio)
    if frames:
        assert asset.length_frames(FPS) == frames
    assert asset.codec and asset.file_size


def test_probe_keeps_exact_ntsc_rate(media):
    assert probe(media / "test_29.97.mp4").fps == Fraction(30000, 1001)


def test_FR_BIN_01_bad_files_are_refused_with_a_reason(media, tmp_path):
    (tmp_path / "empty.mp4").touch()
    (tmp_path / "notes.txt").write_text("x")
    (tmp_path / "fake.png").write_text("not an image")
    for path, reason in (
        (media / "test_corrupt.mp4", "moov atom not found"),
        (tmp_path / "empty.mp4", "empty"),
        (tmp_path / "notes.txt", "not supported"),
        (tmp_path / "fake.png", "could not be read"),
        (tmp_path / "gone.mp4", "could not be opened"),
    ):
        with pytest.raises(ProbeError, match=reason):
            probe(path)


def test_exif_rotation_is_applied(tmp_path):
    image = Image.new("RGB", (40, 20))
    exif = image.getexif()
    exif[0x0112] = 6
    image.save(tmp_path / "p.jpg", exif=exif)
    asset = probe(tmp_path / "p.jpg")
    assert (asset.width, asset.height) == (20, 40)


@pytest.mark.parametrize("name", ["test_1080p_5s.mp4", "test_tone.wav", "test_logo.png"])
def test_FR_BIN_04_thumbnails_are_created_and_cached(media, name):
    asset = probe(media / name)
    path = thumbnails.thumbnail(asset)
    with Image.open(path) as image:
        assert image.width <= 160 and image.height <= 90
    stamp = path.stat().st_mtime_ns
    assert thumbnails.thumbnail(asset) == path and path.stat().st_mtime_ns == stamp


def test_thumbnail_failure_is_reported(media):
    asset = replace(probe(media / "test_1080p_5s.mp4"), path=str(media / "test_corrupt.mp4"))
    with pytest.raises(ffmpeg_runner.FFmpegError):
        thumbnails.thumbnail(asset)


def test_FR_TL_18_waveform_peaks(media):
    asset = probe(media / "test_tone.wav")
    peaks = thumbnails.waveform_peaks(asset)
    assert len(peaks) == pytest.approx(1000, abs=2)
    assert peaks[500] == pytest.approx(TONE_PEAK, rel=0.02)
    assert np.array_equal(peaks, thumbnails.waveform_peaks(asset))


def frame_number_strip(media, tmp_path):
    """A clip whose brightness encodes the frame number, to check frame accuracy."""
    path = tmp_path / "ramp.mp4"
    ffmpeg_runner.run("ffmpeg", [
        "-y", "-v", "error", "-f", "lavfi", "-i", "color=black:s=64x64:r=30:d=3,format=gray,geq=lum=16+2*N",
        "-c:v", "libx264", "-qp", "0", "-g", "250", "-bf", "2", "-pix_fmt", "yuv420p", str(path)])  # fmt: skip
    return probe(path)


def test_frames_are_accurate_for_seek_sequential_and_reverse(media, tmp_path):
    asset = frame_number_strip(media, tmp_path)
    reference = FrameProvider(FrameCache())
    levels = [reference.get(asset, f, FPS, (64, 64))[0] for f in range(90)]
    assert all(b > a for a, b in zip(levels, levels[1:]))  # every frame distinct, in order
    for frame in (1, 37, 60, 89):
        fresh = FrameProvider(FrameCache())
        assert fresh.get(asset, frame, FPS, (64, 64))[0] == levels[frame]
        fresh.close()
    backwards = FrameProvider(FrameCache())
    got = [backwards.get(asset, f, FPS, (64, 64), reverse=True)[0] for f in range(89, -1, -1)]
    assert got == levels[::-1]
    assert reference.get(asset, 500, FPS, (64, 64))[0] == levels[89]  # held last frame
    reference.close()
    backwards.close()


def test_warm_decoder_gives_the_same_frames(media, tmp_path):
    asset = frame_number_strip(media, tmp_path)
    provider, cold = FrameProvider(FrameCache()), FrameProvider(FrameCache())
    provider.get(asset, 0, FPS, (64, 64))
    for frame in (88, 50):  # both too far ahead for the open stream
        provider.warm_up()
        (waiting,) = provider._warm.values()
        assert provider.get(asset, frame, FPS, (64, 64)) == cold.get(asset, frame, FPS, (64, 64))
        assert waiting in provider._streams  # it really was used
    provider.warm_up()
    (waiting,) = provider._warm.values()
    provider.close()
    cold.close()
    assert waiting._proc.poll() is not None


@pytest.mark.parametrize("name", ["test_720p_3s_noaudio.mp4", "test_vfr.mkv", "test_29.97.mp4"])
@pytest.mark.parametrize("fps", ["24", "30", "60"])
def test_last_frame_can_always_be_decoded(media, name, fps):
    asset, rate = probe(media / name), Fraction(fps)
    provider = FrameProvider(FrameCache())
    assert provider.get(asset, asset.length_frames(rate) - 1, rate, (64, 36)) is not None
    provider.close()


def test_decode_of_unreadable_file_returns_none(media):
    asset = replace(probe(media / "test_1080p_5s.mp4"), path=str(media / "test_corrupt.mp4"))
    provider = FrameProvider(FrameCache())
    assert provider.get(asset, 0, FPS, (64, 36)) is None
    provider.close()


def test_frame_cache_stays_within_budget():
    cache = FrameCache(1)
    for i in range(10):
        cache.put(("k", i), bytes(300_000))
    assert cache.size_bytes <= 1024 * 1024
    assert cache.get(("k", 0)) is None and cache.get(("k", 9)) is not None


def rms(samples):
    return float(np.sqrt(np.mean(samples**2)))


def test_FR_AUD_02_04_mixer_gain_fades_and_placement(make_project):
    clip = Clip("a", "tone", 30, 60, volume=2.0, fade_in=30)
    project = make_project({"tone": "test_tone.wav"}, ("audio", (clip,)))
    mixer = AudioMixer(project, 0)
    out = mixer.read(48000 * 4)
    mixer.close()
    second = [out[i * 48000 : (i + 1) * 48000] for i in range(4)]
    assert rms(second[0]) == 0 and rms(second[3]) == 0
    assert rms(second[2]) == pytest.approx(2 * TONE_PEAK / np.sqrt(2), rel=0.02)
    assert rms(second[1][:4800]) < 0.15 * rms(second[1][-4800:])
    late = AudioMixer(project, 75)  # starting mid-clip gives the same samples
    assert np.allclose(late.read(4800), out[75 * 1600 : 75 * 1600 + 4800], atol=0.01)
    late.close()


def test_mixer_crossfades_under_a_dissolve(make_project):
    clips = (
        Clip("a", "v", 0, 60, source_in=0),
        Clip("b", "v", 60, 60, source_in=30, transition_in=Transition("cross_dissolve", 30)),
    )
    project = make_project({"v": "test_1080p_5s.mp4"}, ("video", clips))
    mixer = AudioMixer(project, 0)
    out = mixer.read(48000 * 4)
    mixer.close()
    steady, blend = rms(out[48000:60000]), rms(out[48000 * 2 + 20000 : 48000 * 2 + 28000])
    assert steady > 0.05 and blend > 0.02


def test_settings_round_trip_and_bad_values(data_folder):
    settings = Settings(theme="light", cache_mb=256)
    for i in range(12):
        settings.add_recent(f"C:/p{i}.vedit")
    settings.add_recent("c:/P5.vedit")
    loaded = Settings.load()
    assert (loaded.theme, loaded.cache_mb) == ("light", 256)
    assert len(loaded.recent) == 10 and loaded.recent[0] == "c:/P5.vedit"  # FR-PRJ-04
    (data_folder / "settings.json").write_text('{"theme": "pink", "cache_mb": "lots", "recent": 4}')
    assert Settings.load() == Settings()
    (data_folder / "settings.json").write_text("{oops")
    assert Settings.load() == Settings()


def test_log_files_are_daily_and_limited(data_folder):
    folder = data_folder / "logs"
    folder.mkdir()
    for day in range(1, 21):
        (folder / f"videoeditor-202001{day:02d}.log").touch()
    handler = logger.DailyFileHandler(folder)
    handler.emit(logging.LogRecord("x", logging.INFO, "", 0, "hello", None, None))
    handler.close()
    names = sorted(p.name for p in folder.iterdir())
    assert len(names) == logger.KEEP_FILES
    assert "hello" in (folder / names[-1]).read_text()


def test_FR_PRJ_06_07_backup_and_recovery(make_project, tmp_path, monkeypatch):
    project = make_project({"tone": "test_tone.wav"}, ("audio", ()))
    saved = tmp_path / "p.vedit"
    saved.write_text("{}")
    autosave.write_backup(project, saved)
    backup = autosave.backup_file(project.id)
    os.utime(saved, (time.time() - 100,) * 2)
    (found,) = autosave.find_recoverable()
    assert found.project_path == saved and found.load().id == project.id
    assert autosave.find_for_path(saved).file == backup
    monkeypatch.setattr(autosave, "_is_running", lambda pid: True)
    assert autosave.find_recoverable() == []  # open in another window
    monkeypatch.undo()


def test_backup_older_than_project_or_damaged_is_ignored(make_project, tmp_path):
    project = make_project({}, ("audio", ()))
    autosave.write_backup(project, tmp_path / "p.vedit")
    (tmp_path / "p.vedit").write_text("{}")
    os.utime(tmp_path / "p.vedit", (time.time() + 100,) * 2)
    autosave.backup_file("bad").write_text("{nope")
    assert autosave.find_recoverable() == []
    autosave.remove_backup(project.id)
    assert not autosave.backup_file(project.id).exists()


def test_process_liveness_check():
    child = subprocess.Popen([sys.executable, "-c", "input()"], stdin=subprocess.PIPE)
    assert autosave._is_running(child.pid)
    child.communicate(b"\n")
    assert not autosave._is_running(child.pid)


def test_ffmpeg_is_killed_when_the_app_dies():
    """PRD 9.2: no orphaned FFmpeg, even after a hard crash."""
    code = (
        "import os\nfrom videoeditor.services import ffmpeg_runner as f\n"
        "p=f.spawn('ffmpeg',['-re','-f','lavfi','-i','testsrc','-f','null','-'])\n"
        "print(p.pid, flush=True)\nos._exit(1)"
    )
    env = os.environ | {"PYTHONPATH": str(Path(autosave.__file__).parents[2])}
    out = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True)
    pid = int(out.stdout)
    deadline = time.time() + 5
    while autosave._is_running(pid) and time.time() < deadline:
        time.sleep(0.1)
    assert not autosave._is_running(pid)


def test_FR_APP_08_missing_tools_detected(monkeypatch, tmp_path):
    assert ffmpeg_runner.missing_tools() == []
    monkeypatch.setattr(ffmpeg_runner, "bundle_dir", lambda: tmp_path)
    assert ffmpeg_runner.missing_tools() == ["ffmpeg", "ffprobe"]
    with pytest.raises(ffmpeg_runner.FFmpegError, match="could not be started"):
        ffmpeg_runner.run("ffmpeg", [])

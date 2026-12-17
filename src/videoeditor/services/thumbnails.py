"""Bin thumbnails and timeline waveforms, cached on disk (PRD 6.7)."""

from __future__ import annotations

import hashlib
import subprocess
from pathlib import Path

import numpy as np

from ..domain.model import Asset
from ..resources import data_dir
from . import ffmpeg_runner
from .compositor import upright_image
from .ffmpeg_runner import FFmpegError

THUMB_SIZE = (160, 90)
WAVE_SIZE = (160, 40)
PEAKS_PER_SECOND = 100
_PEAK_RATE = 8000


def _cache_file(asset: Asset, suffix: str) -> Path:
    key = f"{asset.path}|{asset.file_size}|{asset.file_mtime}"
    digest = hashlib.sha256(key.encode()).hexdigest()[:32]
    return data_dir() / "cache" / "thumbs" / (digest + suffix)


def _store(path: Path, write) -> Path:
    """Write via a temporary name so a cancelled task never leaves a broken cache entry."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name("tmp-" + path.name)
    write(temp)
    temp.replace(path)
    return path


def thumbnail(asset: Asset) -> Path:
    """Path of the asset's PNG thumbnail, creating it if needed."""
    target = _cache_file(asset, ".png")
    if target.is_file():
        return target
    if asset.kind == "image":

        def write(temp: Path) -> None:
            picture = upright_image(asset.path)
            picture.thumbnail(THUMB_SIZE)
            picture.save(temp)

    else:
        if asset.kind == "video":
            w, h = THUMB_SIZE
            args = ["-ss", f"{float(asset.duration / 2):.3f}", "-i", asset.path, "-map", "0:v:0",
                    "-frames:v", "1", "-vf", f"scale={w}:{h}:force_original_aspect_ratio=decrease"]  # fmt: skip
        else:
            w, h = WAVE_SIZE
            args = ["-i", asset.path, "-filter_complex",
                    f"[0:a:0]showwavespic=s={w}x{h}:colors=0x4FC3A1", "-frames:v", "1"]  # fmt: skip

        def write(temp: Path) -> None:
            ffmpeg_runner.run("ffmpeg", ["-v", "error", "-y", *args, str(temp)], timeout=120)
            if not temp.is_file():
                raise FFmpegError("No picture could be read from the file.")

    return _store(target, write)


def waveform_peaks(asset: Asset) -> np.ndarray:
    """Peak level (0..1) for every 1/PEAKS_PER_SECOND second of the asset's audio."""
    target = _cache_file(asset, ".npy")
    if target.is_file():
        try:
            return np.load(target)
        except (OSError, ValueError, EOFError):
            target.unlink(missing_ok=True)
    per_peak = _PEAK_RATE // PEAKS_PER_SECOND
    proc = ffmpeg_runner.spawn(
        "ffmpeg",
        ["-v", "error", "-i", asset.path, "-map", "0:a:0", "-ac", "1", "-ar", str(_PEAK_RATE),
         "-f", "s16le", "pipe:1"],
        stdout=subprocess.PIPE,
    )  # fmt: skip
    chunks = []
    try:
        while data := proc.stdout.read(per_peak * 2 * 4096):
            samples = np.frombuffer(data[: len(data) // 2 * 2], np.int16).astype(np.float32)
            padded = np.pad(np.abs(samples), (0, -len(samples) % per_peak))
            chunks.append(padded.reshape(-1, per_peak).max(axis=1) / 32768)
    finally:
        ffmpeg_runner.stop(proc)
    if not chunks:
        raise FFmpegError("No audio could be read from the file.")
    peaks = np.concatenate(chunks)

    def write(temp: Path) -> None:
        with open(temp, "wb") as f:  # np.save would append .npy to a path
            np.save(f, peaks)

    _store(target, write)
    return peaks

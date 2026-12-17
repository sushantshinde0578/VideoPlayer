"""Reads media properties and builds Asset objects (PRD 6.2)."""

from __future__ import annotations

import json
import os
from fractions import Fraction
from pathlib import Path

from PIL import Image, ImageOps

from ..domain.model import Asset, new_id
from . import ffmpeg_runner

VIDEO_EXT = {".mp4", ".mov", ".mkv", ".avi", ".webm"}
AUDIO_EXT = {".mp3", ".wav", ".aac", ".m4a"}
IMAGE_EXT = {".png", ".jpg", ".jpeg"}
SUPPORTED_EXT = VIDEO_EXT | AUDIO_EXT | IMAGE_EXT


class ProbeError(Exception):
    """The file cannot be imported; the message explains why."""


def _fraction(text: str | None) -> Fraction | None:
    try:
        value = Fraction(text or 0)
    except (ValueError, ZeroDivisionError):  # "N/A", "0/0"
        return None
    return value if value > 0 else None


def _display_size(stream: dict) -> tuple[int, int]:
    width, height = int(stream["width"]), int(stream["height"])
    sar = _fraction((stream.get("sample_aspect_ratio") or "1:1").replace(":", "/")) or Fraction(1)
    width = round(width * sar)
    for side in stream.get("side_data_list", []):
        if abs(int(float(side.get("rotation", 0)))) % 180 == 90:
            width, height = height, width
    return width, height


def _probe_image(path: Path) -> dict:
    try:
        with Image.open(path) as image:
            codec = (image.format or "").lower()
            image = ImageOps.exif_transpose(image)
            image.load()
            return {"kind": "image", "width": image.width, "height": image.height, "codec": codec}
    except Exception as e:  # Pillow raises many types on bad data
        raise ProbeError(f"The image could not be read: {e}") from e


def _probe_av(path: Path) -> dict:
    args = ["-v", "error", "-print_format", "json", "-show_format", "-show_streams", str(path)]
    try:
        data = json.loads(ffmpeg_runner.run("ffprobe", args))
    except ffmpeg_runner.FFmpegError as e:
        raise ProbeError(str(e)) from e
    streams = data.get("streams", [])
    audio = next((s for s in streams if s.get("codec_type") == "audio"), None)
    video = next(
        (s for s in streams if s.get("codec_type") == "video"
         and not s.get("disposition", {}).get("attached_pic")), None
    )  # fmt: skip
    main = video or audio
    if main is None:
        raise ProbeError("The file contains no video or audio.")
    duration = _fraction(main.get("duration")) or _fraction(data.get("format", {}).get("duration"))
    if duration is None:
        raise ProbeError("The file has no readable duration; it may be incomplete.")
    info = {
        "kind": "video" if video else "audio", "duration": duration,
        "has_audio": audio is not None, "codec": main.get("codec_name"),
    }  # fmt: skip
    if video:
        info["width"], info["height"] = _display_size(video)
        info["fps"] = _fraction(video.get("r_frame_rate"))
        space = video.get("color_space")
        info["color_space"] = None if space in (None, "unknown", "reserved") else space
    return info


def probe(path: str | Path) -> Asset:
    path = Path(os.path.abspath(path))
    ext = path.suffix.lower()
    if ext not in SUPPORTED_EXT:
        raise ProbeError(f"“{ext or path.name}” files are not supported.")
    try:
        stat = path.stat()
    except OSError as e:
        raise ProbeError(f"The file could not be opened: {e.strerror or e}") from e
    if stat.st_size == 0:
        raise ProbeError("The file is empty.")
    info = _probe_image(path) if ext in IMAGE_EXT else _probe_av(path)
    return Asset(
        id=new_id(), path=str(path), file_size=stat.st_size, file_mtime=stat.st_mtime, **info
    )


def is_online(asset: Asset) -> bool:
    return os.path.isfile(asset.path)

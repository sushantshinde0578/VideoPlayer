"""Frame-based time helpers. Timeline time is always an integer frame count."""

from __future__ import annotations

from fractions import Fraction

# Container durations are rounded; forgive up to 1% of a frame before flooring.
_FRAME_TOLERANCE = Fraction(1, 100)


def parse_fps(text: str | int | Fraction) -> Fraction:
    fps = Fraction(text)
    if fps <= 0:
        raise ValueError(f"Frame rate must be positive, got {text}")
    return fps


def frames_to_seconds(frames: int, fps: Fraction) -> Fraction:
    return Fraction(frames) / fps


def seconds_to_frames(seconds: Fraction, fps: Fraction) -> int:
    """Nearest frame (halves round up)."""
    return int((Fraction(seconds) * fps + Fraction(1, 2)) // 1)


def whole_frames(seconds: Fraction, fps: Fraction) -> int:
    """Number of complete timeline frames that fit in a media duration (at least 1)."""
    return max(1, int((Fraction(seconds) * fps + _FRAME_TOLERANCE) // 1))


def rescale_frames(frames: int, old: Fraction, new: Fraction) -> int:
    return seconds_to_frames(frames_to_seconds(frames, old), new)


def nominal_rate(fps: Fraction) -> int:
    """Integer rate used to count frames in timecode (30 for 29.97)."""
    return max(1, int((fps + Fraction(1, 2)) // 1))


def format_timecode(frame: int, fps: Fraction) -> str:
    """Non-drop-frame HH:MM:SS:FF."""
    rate = nominal_rate(fps)
    sign = "-" if frame < 0 else ""
    seconds, ff = divmod(abs(frame), rate)
    minutes, ss = divmod(seconds, 60)
    hh, mm = divmod(minutes, 60)
    return f"{sign}{hh:02d}:{mm:02d}:{ss:02d}:{ff:02d}"

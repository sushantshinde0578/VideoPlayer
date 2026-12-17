"""FFmpeg argument fragments shared by preview decoding and export.

Both use the same seek and frame-rate conversion, so source frame N is the same
picture in the preview and in the exported file.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from fractions import Fraction

from ..domain.model import Asset


def sec(value: Fraction | float) -> str:
    return f"{float(value):.6f}"


def color_matrix(asset: Asset) -> str:
    """Matrix to assume when decoding; untagged HD files are BT.709 by convention."""
    known = {
        "bt709": "bt709", "smpte170m": "smpte170m", "bt470bg": "smpte170m",
        "bt2020nc": "bt2020", "bt2020c": "bt2020", "smpte240m": "smpte240m", "fcc": "fcc",
    }  # fmt: skip
    if asset.color_space in known:
        return known[asset.color_space]
    return "bt709" if (asset.height or 0) >= 720 else "smpte170m"


@dataclass(frozen=True, slots=True)
class VideoRead:
    input_args: list[str]
    filters: str  # produces project-rate frames
    skip: int = 0  # leading frames the reader must discard


def video_read(asset: Asset, source_frame: int, fps: Fraction, count: int | None = None) -> VideoRead:
    """Read an asset from `source_frame` (project frames).

    Seeking lands slightly early and the extra frames are dropped: a seek past the
    last decodable frame returns nothing, which would lose the end of slow sources.
    With `count` the filters do the dropping; without it the caller drops `skip` frames.
    """
    length = asset.length_frames(fps) or 1
    first = min(max(0, source_frame), length - 1)
    lead = math.ceil(fps / (asset.fps or fps)) + 1
    one_second = math.ceil(fps)
    if first >= length - one_second:
        lead = one_second
    lead = min(lead, first)
    args = ["-ss", sec(Fraction(first - lead) / fps)]
    if count is not None:
        args += ["-t", sec(Fraction(lead + count + 2) / fps)]
    args += ["-i", asset.path]
    chain = [f"fps={fps}:start_time=0"]
    if count is not None:
        chain.append("tpad=stop=-1:stop_mode=clone")
        chain.append(f"trim=start_frame={lead}:end_frame={lead + count}")
        lead = 0
    return VideoRead(args, ",".join(chain), lead)


def fitted_size(content: tuple[float, float], frame: tuple[int, int], scale: float) -> tuple[int, int]:
    """Size at which content is drawn: scale 1.0 fits it inside the frame."""
    ratio = min(frame[0] / content[0], frame[1] / content[1]) * scale
    return max(2, round(content[0] * ratio)), max(2, round(content[1] * ratio))

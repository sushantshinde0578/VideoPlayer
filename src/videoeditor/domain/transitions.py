"""Transition type and the blend maths shared by preview and export.

A transition occupies the first `duration` frames of the later clip. Clips stay
side by side; the earlier clip keeps playing from its trimmed-off footage (or
holds its last frame when there is none).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

TransitionKind = Literal["cross_dissolve", "fade_black", "fade_white"]
TRANSITION_LABELS = {
    "cross_dissolve": "Cross-dissolve",
    "fade_black": "Fade through black",
    "fade_white": "Fade through white",
}

# FFmpeg xfade names; blend_weights reproduces the same curves.
XFADE_NAMES = {"cross_dissolve": "fade", "fade_black": "fadeblack", "fade_white": "fadewhite"}


@dataclass(frozen=True, slots=True)
class Transition:
    kind: TransitionKind
    duration: int


def _smoothstep(edge0: float, edge1: float, x: float) -> float:
    t = min(1.0, max(0.0, (x - edge0) / (edge1 - edge0)))
    return t * t * (3 - 2 * t)


def blend_weights(kind: str, index: int, duration: int) -> tuple[float, float, float]:
    """Weights of (outgoing clip, solid colour, incoming clip) at a frame. Sums to 1."""
    p = 1.0 - index / duration  # 1 -> 0, as in FFmpeg's xfade
    if kind == "cross_dissolve":
        return p, 0.0, 1.0 - p
    keep_out = _smoothstep(0.8, 1.0, p)
    colour_in = _smoothstep(0.2, 1.0, p)
    out = keep_out * p
    incoming = (1 - colour_in) * (1 - p)
    return out, 1.0 - out - incoming, incoming

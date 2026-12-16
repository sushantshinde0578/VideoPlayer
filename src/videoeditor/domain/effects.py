"""Effect value types."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

Easing = Literal["linear", "ease_in", "ease_out", "ease_in_out", "hold"]


@dataclass(frozen=True, slots=True)
class Keyframe:
    """Stored in the schema now; editing and rendering keyframes is Phase 2."""

    time: int
    value: float
    easing: Easing = "linear"


@dataclass(frozen=True, slots=True)
class TextProps:
    content: str = "Title"
    font_family: str = "Segoe UI"
    font_size: int = 96  # pixels at the project resolution
    color: str = "#FFFFFF"
    background: str | None = None
    align: Literal["left", "center", "right"] = "center"
    position: tuple[float, float] = (0.0, 0.0)  # offset from centre, -1..1

"""Locations of bundled files and per-user data."""

from __future__ import annotations

import os
import sys
from pathlib import Path


def bundle_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys._MEIPASS)
    return Path(__file__).resolve().parents[2]


def asset_path(name: str) -> Path:
    return bundle_dir() / "assets" / name


def data_dir() -> Path:
    """%APPDATA%\\VideoEditor, or VIDEOEDITOR_DATA for tests."""
    override = os.environ.get("VIDEOEDITOR_DATA")
    if override:
        return Path(override)
    return Path(os.environ.get("APPDATA", Path.home())) / "VideoEditor"


def log_dir() -> Path:
    return data_dir() / "logs"

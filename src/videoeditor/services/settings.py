"""User settings stored as JSON in the data folder."""

from __future__ import annotations

import json
import logging
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path

from ..resources import data_dir
from .project_storage import atomic_write

log = logging.getLogger(__name__)
MAX_RECENT = 10
PREVIEW_QUALITIES = {"Full": 1.0, "Half": 0.5, "Quarter": 0.25}


@dataclass
class Settings:
    theme: str = "dark"
    cache_mb: int = 512
    preview_quality: str = "Half"
    autosave_seconds: int = 60
    scratch_folder: str = ""  # empty = system temporary folder
    snapping: bool = True
    recent: list[str] = field(default_factory=list)
    geometry: str = ""  # base64 Qt window geometry and dock layout
    layout: str = ""

    @classmethod
    def path(cls) -> Path:
        return data_dir() / "settings.json"

    @classmethod
    def load(cls) -> "Settings":
        settings = cls()
        try:
            data = json.loads(cls.path().read_text(encoding="utf-8"))
        except FileNotFoundError:
            return settings
        except (OSError, ValueError) as e:
            log.error("Settings unreadable, using defaults: %s", e)
            return settings
        if isinstance(data, dict):
            for f in fields(cls):
                if type(data.get(f.name)) is type(getattr(settings, f.name)):
                    setattr(settings, f.name, data[f.name])
        if settings.theme not in ("dark", "light"):
            settings.theme = "dark"
        if settings.preview_quality not in PREVIEW_QUALITIES:
            settings.preview_quality = "Half"
        settings.cache_mb = min(8192, max(64, settings.cache_mb))
        settings.autosave_seconds = min(3600, max(10, settings.autosave_seconds))
        return settings

    def save(self) -> None:
        try:
            atomic_write(self.path(), json.dumps(asdict(self), indent=1))
        except OSError as e:
            log.error("Settings could not be saved: %s", e)

    def add_recent(self, path: str) -> None:
        others = [p for p in self.recent if p.lower() != path.lower()]
        self.recent = [path, *others][:MAX_RECENT]
        self.save()

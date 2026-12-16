"""Reads and writes .vedit project files (JSON) with schema migration."""

from __future__ import annotations

import json
import os
import tempfile
from dataclasses import asdict, fields, replace
from fractions import Fraction
from pathlib import Path
from typing import Any, Callable

from ..domain.effects import Keyframe, TextProps
from ..domain.model import (
    SCHEMA_VERSION, Asset, Clip, Project, ProjectSettings, Sequence, Track, now_iso,
)  # fmt: skip
from ..domain.transitions import Transition
from ..domain.validation import ValidationError, validate_project

PROJECT_SUFFIX = ".vedit"


class ProjectFileError(Exception):
    """The file is not a readable project."""


class ProjectTooNewError(ProjectFileError):
    """The file was written by a newer version of the app."""


# Maps a schema version to a function that upgrades the raw dict to the next one.
MIGRATIONS: dict[int, Callable[[dict], dict]] = {}


def _encode(value: Any) -> Any:
    if isinstance(value, Fraction):
        return str(value)
    raise TypeError(f"Cannot save {type(value)}")


def project_to_dict(project: Project) -> dict:
    data = asdict(project)
    data["assets"] = list(data["assets"].values())
    return data


def _build(cls, data: dict, **converters: Callable) -> Any:
    """Create a dataclass from a dict; unknown keys are ignored, missing ones use defaults."""
    kwargs = {}
    for f in fields(cls):
        if f.name in data:
            value = data[f.name]
            convert = converters.get(f.name)
            kwargs[f.name] = convert(value) if convert and value is not None else value
    return cls(**kwargs)


def _clip(d: dict) -> Clip:
    return _build(
        Clip, d, speed=Fraction, position=tuple, crop=tuple,
        text=lambda t: _build(TextProps, t, position=tuple),
        transition_in=lambda t: _build(Transition, t),
        keyframes=lambda ks: {n: tuple(_build(Keyframe, k) for k in v) for n, v in ks.items()},
    )  # fmt: skip


def project_from_dict(data: dict) -> Project:
    try:
        version = data["schema_version"]
        if version > SCHEMA_VERSION:
            raise ProjectTooNewError(
                "This project was made with a newer version of VideoEditor. Update the app to open it."
            )
        while version < SCHEMA_VERSION:
            data = MIGRATIONS[version](data)
            version = data["schema_version"]
        project = _build(
            Project, data,
            settings=lambda s: _build(ProjectSettings, s, fps=Fraction),
            assets=lambda items: {
                a["id"]: _build(Asset, a, duration=Fraction, fps=Fraction) for a in items
            },
            sequence=lambda s: Sequence(
                tuple(
                    _build(Track, t, clips=lambda cs: tuple(_clip(c) for c in cs))
                    for t in s["tracks"]
                )
            ),
        )  # fmt: skip
        validate_project(project)
        return project
    except ProjectFileError:
        raise
    except (KeyError, TypeError, ValueError, AttributeError, ZeroDivisionError) as e:
        detail = str(e) if isinstance(e, ValidationError) else f"{type(e).__name__}: {e}"
        raise ProjectFileError(f"The project file is damaged ({detail}).") from e


def atomic_write(path: Path, text: str) -> None:
    """Write next to the target then rename, so a crash never leaves a half-written file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp = tempfile.mkstemp(dir=path.parent, prefix=path.name, suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.replace(temp, path)
    except BaseException:
        Path(temp).unlink(missing_ok=True)
        raise


def _relative(asset_path: str, folder: Path) -> str:
    try:
        return os.path.relpath(asset_path, folder)
    except ValueError:  # different drive
        return ""


def save_project(project: Project, path: Path) -> None:
    project.modified_at = now_iso()
    data = project_to_dict(project)
    for asset in data["assets"]:
        asset["relative_hint"] = _relative(asset["path"], path.parent)
    atomic_write(path, json.dumps(data, default=_encode, indent=1, ensure_ascii=False))


def read_json(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except OSError as e:
        raise ProjectFileError(f"The file could not be read: {e.strerror or e}") from e
    except ValueError as e:
        raise ProjectFileError("The project file is damaged (it is not valid JSON).") from e
    if not isinstance(data, dict):
        raise ProjectFileError("This is not a VideoEditor project.")
    return data


def load_project(path: Path) -> Project:
    project = project_from_dict(read_json(path))
    resolve_moved_assets(project, path.parent)
    return project


def resolve_moved_assets(project: Project, folder: Path) -> None:
    """If media moved together with the project file, follow the relative path."""
    for asset in list(project.assets.values()):
        if asset.relative_hint and not Path(asset.path).exists():
            candidate = Path(os.path.normpath(folder / asset.relative_hint))
            if candidate.is_file():
                project.assets[asset.id] = replace(asset, path=str(candidate))

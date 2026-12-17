"""Autosave backups and crash recovery (PRD 6.1)."""

from __future__ import annotations

import ctypes
import json
import logging
import os
import sys
from dataclasses import dataclass
from pathlib import Path

from ..domain.model import Project
from ..resources import data_dir
from .project_storage import (
    ProjectFileError, _encode, atomic_write, project_from_dict, project_to_dict, read_json,
)  # fmt: skip

log = logging.getLogger(__name__)
_META = "_autosave"


@dataclass(frozen=True)
class Backup:
    file: Path
    project_path: Path
    name: str

    def load(self) -> Project:
        return project_from_dict(read_json(self.file))


def _folder() -> Path:
    return data_dir() / "autosave"


def backup_file(project_id: str) -> Path:
    return _folder() / f"{project_id}.vedit.bak"


def write_backup(project: Project, project_path: Path) -> None:
    data = project_to_dict(project)
    data[_META] = {"path": str(project_path), "pid": os.getpid()}
    atomic_write(backup_file(project.id), json.dumps(data, default=_encode, ensure_ascii=False))


def remove_backup(project_id: str) -> None:
    try:
        backup_file(project_id).unlink(missing_ok=True)
    except OSError as e:
        log.error("Backup could not be removed: %s", e)


def _is_running(pid: int) -> bool:
    if pid == os.getpid() or sys.platform != "win32":
        return False
    k32 = ctypes.WinDLL("kernel32")
    k32.OpenProcess.restype = ctypes.c_void_p
    k32.CloseHandle.argtypes = [ctypes.c_void_p]
    k32.GetExitCodeProcess.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_ulong)]
    handle = k32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return False
    code = ctypes.c_ulong()
    k32.GetExitCodeProcess(handle, ctypes.byref(code))
    k32.CloseHandle(handle)
    return code.value == 259  # STILL_ACTIVE


def _read_backup(file: Path) -> Backup | None:
    try:
        data = read_json(file)
        meta = data[_META]
        if _is_running(int(meta["pid"])):
            return None  # open in another window right now
        return Backup(file, Path(meta["path"]), str(data["name"]))
    except (ProjectFileError, KeyError, TypeError, ValueError) as e:
        log.error("Ignoring unreadable backup %s: %s", file, e)
        return None


def find_recoverable() -> list[Backup]:
    """Backups newer than their project file, left behind by a crash."""
    found = []
    for file in _folder().glob("*.vedit.bak"):
        backup = _read_backup(file)
        if backup is None:
            continue
        try:
            newer = file.stat().st_mtime > backup.project_path.stat().st_mtime
        except OSError:
            newer = True  # the project file is gone; the backup is all that is left
        if newer:
            found.append(backup)
    return found


def find_for_path(project_path: Path) -> Backup | None:
    """A backup of a project whose own file is damaged."""
    wanted = os.path.normcase(os.path.abspath(project_path))
    for file in _folder().glob("*.vedit.bak"):
        backup = _read_backup(file)
        if backup and os.path.normcase(os.path.abspath(backup.project_path)) == wanted:
            return backup
    return None

"""Starts the bundled FFmpeg tools. Nothing else in the app spawns processes."""

from __future__ import annotations

import ctypes
import logging
import subprocess
import sys
from ctypes import wintypes
from pathlib import Path

from ..resources import bundle_dir

log = logging.getLogger(__name__)
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


class FFmpegError(Exception):
    """FFmpeg or ffprobe failed; the message is its error output."""


def tool_path(name: str) -> Path:
    return bundle_dir() / "ffmpeg" / f"{name}.exe"


def missing_tools() -> list[str]:
    return [n for n in ("ffmpeg", "ffprobe") if not tool_path(n).is_file()]


def _create_kill_job():
    """A Windows job object that kills its processes when this app ends, even by a crash."""
    if sys.platform != "win32":
        return None

    class Limits(ctypes.Structure):
        # JOBOBJECT_EXTENDED_LIMIT_INFORMATION; only LimitFlags is used.
        _fields_ = [
            ("times", ctypes.c_int64 * 2), ("LimitFlags", wintypes.DWORD),
            ("sizes", ctypes.c_size_t * 2), ("ActiveProcessLimit", wintypes.DWORD),
            ("Affinity", ctypes.c_size_t), ("priority", wintypes.DWORD * 2),
            ("io", ctypes.c_uint64 * 6), ("memory", ctypes.c_size_t * 4),
        ]  # fmt: skip

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateJobObjectW.restype = wintypes.HANDLE
    k32.SetInformationJobObject.argtypes = [
        wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD
    ]  # fmt: skip
    k32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    job = k32.CreateJobObjectW(None, None)
    limits = Limits(LimitFlags=0x2000)  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    if not job or not k32.SetInformationJobObject(job, 9, ctypes.byref(limits), ctypes.sizeof(limits)):
        log.error("Could not create job object: %s", ctypes.get_last_error())
        return None
    return lambda proc: k32.AssignProcessToJobObject(job, int(proc._handle))


_assign_to_job = _create_kill_job()


def spawn(tool: str, args: list[str], **popen) -> subprocess.Popen:
    command = [str(tool_path(tool)), *args]
    log.debug("%s", subprocess.list2cmdline(command))
    popen.setdefault("stdin", subprocess.DEVNULL)
    popen.setdefault("stdout", subprocess.DEVNULL)
    popen.setdefault("stderr", subprocess.DEVNULL)
    try:
        proc = subprocess.Popen(command, creationflags=NO_WINDOW, **popen)
    except OSError as e:
        raise FFmpegError(f"{tool} could not be started: {e}") from e
    if _assign_to_job:
        _assign_to_job(proc)
    return proc


def run(tool: str, args: list[str], timeout: float = 60) -> bytes:
    """Run to completion and return stdout; raise FFmpegError with stderr on failure."""
    proc = spawn(tool, args, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        out, err = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.communicate()
        raise FFmpegError(f"{tool} did not finish within {timeout:.0f} seconds.") from None
    if proc.returncode != 0:
        message = err.decode("utf-8", "replace").strip() or f"{tool} exit code {proc.returncode}"
        raise FFmpegError(message)
    return out


def stop(proc: subprocess.Popen, grace: float = 0) -> None:
    """Terminate, wait up to `grace` seconds, then kill."""
    if proc.poll() is None:
        proc.terminate()
        try:
            proc.wait(timeout=grace or 2)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()
    for pipe in (proc.stdout, proc.stderr):
        if pipe:
            pipe.close()

"""Application startup: logging, crash handler, FFmpeg check and main window."""

from __future__ import annotations

import logging
import os
import sys
import tempfile
import threading
import traceback
from pathlib import Path

from PySide6.QtCore import QObject, QTimer, Signal
from PySide6.QtWidgets import QApplication, QMessageBox

from . import __version__
from .domain.model import Project
from .resources import log_dir
from .services import ffmpeg_runner
from .services.logger import configure_logging
from .services.settings import Settings
from .ui.main_window import MainWindow
from .ui.theme import apply_theme

log = logging.getLogger("videoeditor")


class CrashHandler(QObject):
    """Logs unhandled exceptions from any thread and shows one dialog at a time."""

    _crashed = Signal(str)

    def __init__(self) -> None:
        super().__init__()
        self._showing = False
        self._crashed.connect(self._show)
        sys.excepthook = self._handle
        threading.excepthook = lambda a: self._handle(a.exc_type, a.exc_value, a.exc_traceback)

    def _handle(self, kind, value, trace) -> None:
        if issubclass(kind, KeyboardInterrupt):
            QApplication.quit()
            return
        log.error("Unhandled exception\n%s", "".join(traceback.format_exception(kind, value, trace)))
        self._crashed.emit(f"{kind.__name__}: {value}")

    def _show(self, summary: str) -> None:
        if self._showing:
            return
        self._showing = True
        QMessageBox.critical(
            None, "Something went wrong",
            f"{summary}\n\nYou can keep working, but save your project soon.\n"
            f"Details are in the log folder:\n{log_dir()}",
        )  # fmt: skip
        self._showing = False


def _smoke_test() -> int:
    """Used by the build: check that the packaged app can start and run its tools."""
    os.environ["VIDEOEDITOR_DATA"] = tempfile.mkdtemp(prefix="videoeditor-smoke-")
    window = MainWindow(Settings())
    window.controller.open_project(Project.new("Smoke test"), Path("smoke.vedit"))
    window.controller.add_title(0)
    QApplication.processEvents()
    ok = window.controller.project.sequence.duration > 0
    for tool in ("ffmpeg", "ffprobe"):
        ok = ok and ffmpeg_runner.run(tool, ["-version"]).startswith(tool.encode())
    import sounddevice  # noqa: F401  loads the bundled PortAudio library

    window.shutdown()
    return 0 if ok else 1


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv if argv is None else argv
    configure_logging()
    log.info("VideoEditor %s starting", __version__)
    app = QApplication(argv[:1])
    app.setApplicationName("VideoEditor")
    app.setApplicationVersion(__version__)
    missing = ffmpeg_runner.missing_tools()
    if missing:
        log.error("Missing tools: %s", missing)
        QMessageBox.critical(
            None, "FFmpeg is missing",
            "FFmpeg is missing from the application folder. Reinstall VideoEditor.",
        )  # fmt: skip
        return 1
    if "--smoke-test" in argv:
        apply_theme(app, "dark")
        return _smoke_test()
    app.crash_handler = CrashHandler()
    settings = Settings.load()
    apply_theme(app, settings.theme)
    window = MainWindow(settings)
    window.show()
    files = [a for a in argv[1:] if not a.startswith("-")]
    if files:
        QTimer.singleShot(0, lambda: window.open_path(Path(files[0])))
    else:
        QTimer.singleShot(0, window.offer_recovery)
    code = app.exec()
    log.info("VideoEditor closed")
    return code

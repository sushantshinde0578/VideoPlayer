"""Runs an export on a worker thread and reports back through signals."""

from __future__ import annotations

import logging
import threading

from PySide6.QtCore import QObject, Signal

from ..domain.model import Project
from ..services import export as export_service
from ..services.export import ExportCancelled, ExportError, ExportSettings

log = logging.getLogger(__name__)


class ExportController(QObject):
    progress = Signal(float)  # 0..1
    finished = Signal(str)  # output path
    failed = Signal(str)
    cancelled = Signal()

    def __init__(self, scratch_folder: str = "") -> None:
        super().__init__()
        self.scratch = scratch_folder
        self._cancel = threading.Event()
        self._thread: threading.Thread | None = None

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self, project: Project, settings: ExportSettings) -> None:
        self._cancel.clear()
        self._thread = threading.Thread(
            target=self._run, args=(project.snapshot(), settings), name="export", daemon=True
        )
        self._thread.start()

    def _run(self, project: Project, settings: ExportSettings) -> None:
        try:
            export_service.export(project, settings, self.progress.emit, self._cancel, self.scratch)
        except ExportCancelled:
            self.cancelled.emit()
        except ExportError as e:
            self.failed.emit(str(e))
        except Exception as e:
            log.exception("Export crashed")
            self.failed.emit(f"Unexpected error: {e}")
        else:
            self.finished.emit(settings.path)

    def cancel(self) -> None:
        self._cancel.set()

    def wait(self, timeout: float = 8) -> None:
        if self._thread:
            self._thread.join(timeout)

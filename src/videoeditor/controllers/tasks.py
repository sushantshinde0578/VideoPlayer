"""Runs work on the thread pool and delivers results on the UI thread."""

from __future__ import annotations

import logging
from typing import Any, Callable

from PySide6.QtCore import QObject, QRunnable, QThreadPool, Signal, Slot

log = logging.getLogger(__name__)


class _Signals(QObject):
    finished = Signal(object, object)  # result, error


class _Job(QRunnable):
    def __init__(self, work: Callable[[], Any]) -> None:
        super().__init__()
        self.setAutoDelete(False)  # kept alive by TaskRunner until the result arrives
        self.work = work
        self.signals = _Signals()

    def run(self) -> None:
        try:
            result, error = self.work(), None
        except Exception as e:
            result, error = None, e
        try:
            self.signals.finished.emit(result, error)
        except RuntimeError:
            pass  # the app closed while this was running


class TaskRunner(QObject):
    """`label`s of running tasks are shown in the status bar."""

    active_changed = Signal(list)

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._pool = QThreadPool(self)
        self._pool.setMaxThreadCount(4)
        self._jobs: dict[_Job, tuple[str, Callable, Callable]] = {}

    def run(
        self,
        label: str,
        work: Callable[[], Any],
        done: Callable[[Any], None],
        failed: Callable[[Exception], None] | None = None,
    ) -> None:
        job = _Job(work)
        self._jobs[job] = (label, done, failed or (lambda e: log.error("%s failed: %s", label, e)))
        # The bound QObject receiver makes Qt deliver this on the UI thread.
        job.signals.job = job
        job.signals.finished.connect(self._on_finished)
        log.info("Started: %s", label)
        self._pool.start(job)
        self.active_changed.emit(self.labels)

    @Slot(object, object)
    def _on_finished(self, result: Any, error: Exception | None) -> None:
        job = self.sender().job
        label, done, failed = self._jobs.pop(job)
        log.info("Finished: %s", label)
        self.active_changed.emit(self.labels)
        if error is None:
            done(result)
        else:
            failed(error)

    @property
    def labels(self) -> list[str]:
        return [label for label, _, _ in self._jobs.values()]

    def shutdown(self) -> None:
        self._pool.clear()
        self._pool.waitForDone(3000)

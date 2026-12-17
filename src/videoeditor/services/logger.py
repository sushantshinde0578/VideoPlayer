"""Daily log files, keeping the newest 14 (PRD 9.3)."""

from __future__ import annotations

import logging
from datetime import date

from ..resources import log_dir

KEEP_FILES = 14


class DailyFileHandler(logging.FileHandler):
    """Writes to videoeditor-YYYYMMDD.log, switching file when the date changes."""

    def __init__(self, folder):
        self.folder = folder
        self.day = date.today()
        folder.mkdir(parents=True, exist_ok=True)
        super().__init__(self._path(), encoding="utf-8")
        self._prune()

    def _path(self):
        return self.folder / f"videoeditor-{self.day:%Y%m%d}.log"

    def _prune(self):
        for old in sorted(self.folder.glob("videoeditor-*.log"))[:-KEEP_FILES]:
            try:
                old.unlink()
            except OSError:
                pass  # open in another program; try again next time

    def emit(self, record):
        if date.today() != self.day:
            self.day = date.today()
            self.close()
            self.baseFilename = str(self._path())
            self._prune()
        super().emit(record)


def configure_logging() -> None:
    root = logging.getLogger("videoeditor")
    if root.handlers:
        return
    handler = DailyFileHandler(log_dir())
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)-5s %(name)s: %(message)s"))
    root.addHandler(handler)
    root.setLevel(logging.DEBUG)
    root.propagate = False

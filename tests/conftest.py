import os
import subprocess
from fractions import Fraction
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QPA_FONTDIR", "C:/Windows/Fonts")

import pytest

ROOT = Path(__file__).resolve().parents[1]
MEDIA = ROOT / "tests" / "media"


@pytest.fixture(autouse=True)
def data_folder(tmp_path_factory, monkeypatch):
    """Keeps tests away from the user's real settings, logs and autosaves."""
    folder = tmp_path_factory.mktemp("data")
    monkeypatch.setenv("VIDEOEDITOR_DATA", str(folder))
    return folder


@pytest.fixture(scope="session")
def media() -> Path:
    if not (MEDIA / "test_corrupt.mp4").exists():
        subprocess.run(["cmd", "/c", str(ROOT / "scripts" / "make_test_media.bat")], check=True)
    return MEDIA


@pytest.fixture
def make_project(media, qapp):
    """Builds a small project from test media; `assets` maps short names to files."""
    from videoeditor.domain.model import Project, ProjectSettings, Sequence, Track
    from videoeditor.services.ffprobe import probe

    def build(assets: dict[str, str], *tracks, width=640, height=360, fps="30"):
        from dataclasses import replace

        project = Project.new("Test", ProjectSettings(width, height, Fraction(fps)))
        project.assets = {k: replace(probe(media / f), id=k) for k, f in assets.items()}
        project.sequence = Sequence(
            tuple(Track(f"T{i}", kind, f"T{i}", clips=clips) for i, (kind, clips) in enumerate(tracks))
        )
        return project

    return build

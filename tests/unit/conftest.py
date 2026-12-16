from fractions import Fraction

import pytest

from videoeditor.domain.model import Asset, Clip, Project, Sequence, Track


@pytest.fixture
def project():
    """30 fps. V has c1 [0,100) and c2 [100,200) touching, then c3 [250,300); A has m1."""
    p = Project.new("Test")
    p.assets = {
        "vid": Asset("vid", "C:/m/a.mp4", "video", duration=Fraction(10), width=1920, height=1080,
                     fps=Fraction(25), has_audio=True),
        "mus": Asset("mus", "C:/m/b.mp3", "audio", duration=Fraction(20), has_audio=True),
        "img": Asset("img", "C:/m/c.png", "image", width=512, height=512),
        "unused": Asset("unused", "C:/m/d.png", "image", width=10, height=10),
    }  # fmt: skip
    p.sequence = Sequence((
        Track("V2", "video", "Video 2"),
        Track("V", "video", "Video 1", clips=(
            Clip("c1", "vid", 0, 100, source_in=20),
            Clip("c2", "vid", 100, 100, source_in=50),
            Clip("c3", "vid", 250, 50, source_in=20),
        )),
        Track("A", "audio", "Audio 1", clips=(Clip("m1", "mus", 0, 300),)),
    ))  # fmt: skip
    return p

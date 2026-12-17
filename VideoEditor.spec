# PyInstaller build: the windowed app with FFmpeg and the theme files.
import re
from pathlib import Path

from PyInstaller.utils.win32.versioninfo import (
    FixedFileInfo, StringFileInfo, StringStruct, StringTable, VarFileInfo, VarStruct, VSVersionInfo,
)

root = Path(SPECPATH)
version = re.search(r'__version__ = "(.+?)"', (root / "src/videoeditor/__init__.py").read_text())[1]
numbers = tuple(int(n) for n in version.split(".")) + (0,)
info = VSVersionInfo(
    ffi=FixedFileInfo(filevers=numbers, prodvers=numbers),
    kids=[
        StringFileInfo([StringTable("040904B0", [
            StringStruct("FileDescription", "VideoEditor"),
            StringStruct("ProductName", "VideoEditor"),
            StringStruct("FileVersion", version),
            StringStruct("ProductVersion", version),
            StringStruct("OriginalFilename", "VideoEditor.exe"),
        ])]),
        VarFileInfo([VarStruct("Translation", [1033, 1200])]),
    ],
)

a = Analysis(
    [str(root / "src/videoeditor/__main__.py")],
    pathex=[str(root / "src")],
    datas=[(str(root / "assets"), "assets"), (str(root / "ffmpeg"), "ffmpeg")],
    excludes=["tkinter", "PySide6.QtQml", "PySide6.QtQuick", "PySide6.QtNetwork", "pytest", "PIL._avif"],
)

# Qt parts the app never loads. QtSvg, opengl32sw etc. arrive as dependencies of plugins.
UNUSED = ("opengl32sw", "Qt6Quick", "Qt6Qml", "Qt6Pdf", "Qt6Network", "Qt6VirtualKeyboard", "Qt6OpenGL")
a.binaries = [b for b in a.binaries if not any(u in b[0] for u in UNUSED)]
# PyInstaller copies FFmpeg's DLLs to the top folder as well; the tools use the ones beside them.
shipped = {f.name.lower() for f in (root / "ffmpeg").iterdir()}
a.binaries = [b for b in a.binaries if Path(b[0]).parent.name == "ffmpeg" or b[0].lower() not in shipped]
a.datas = [d for d in a.datas if "translations" not in d[0]]

# Two forms of the same app: a portable single exe, which unpacks itself at every start,
# and a folder that starts faster and is what the installer ships.
pyz = PYZ(a.pure)
common = dict(
    name="VideoEditor", console=False, upx=False, icon=str(root / "assets/icon.ico"), version=info
)
portable = EXE(pyz, a.scripts, a.binaries, a.datas, **common)
launcher = EXE(pyz, a.scripts, exclude_binaries=True, **common)
folder = COLLECT(launcher, a.binaries, a.datas, name="VideoEditor", upx=False)

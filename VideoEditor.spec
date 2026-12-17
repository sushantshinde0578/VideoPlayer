# PyInstaller build: one windowed exe containing FFmpeg and the theme files.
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
    excludes=["tkinter", "PySide6.QtQml", "PySide6.QtQuick", "PySide6.QtNetwork", "pytest"],
)

# Qt parts the app never loads. QtSvg, opengl32sw etc. arrive as dependencies of plugins.
UNUSED = ("opengl32sw", "Qt6Quick", "Qt6Qml", "Qt6Pdf", "Qt6Network", "Qt6VirtualKeyboard", "Qt6OpenGL")
a.binaries = [b for b in a.binaries if not any(u in b[0] for u in UNUSED)]
a.datas = [d for d in a.datas if "translations" not in d[0]]

exe = EXE(
    PYZ(a.pure), a.scripts, a.binaries, a.datas,
    name="VideoEditor", console=False, upx=False,
    icon=str(root / "assets/icon.ico"), version=info,
)

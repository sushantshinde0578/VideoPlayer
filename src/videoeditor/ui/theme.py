"""Colours, stylesheet and icons for the dark and light themes."""

from __future__ import annotations

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QFont, QIcon, QPainter, QPalette, QPixmap
from PySide6.QtWidgets import QApplication

from ..resources import asset_path

DARK = {
    "bg": "#16181D", "panel": "#1E2128", "raised": "#2A2E37", "hover": "#353A45",
    "line": "#343944", "text": "#E4E7EC", "muted": "#9AA2B1", "disabled": "#5C6370",
    "accent": "#FF8A4C", "on_accent": "#1A1208", "danger": "#F0616D",
    "lane": "#1A1D23", "lane_alt": "#1D2027",
    "video": "#3E6C9E", "image": "#75569E", "audio": "#2F7D68", "text_clip": "#8F6226",
    "clip_text": "#F5F7FA", "wave": "#7FD9BF",
}  # fmt: skip
LIGHT = {
    "bg": "#E6E8EC", "panel": "#F5F6F8", "raised": "#FFFFFF", "hover": "#DDE1E8",
    "line": "#C6CBD4", "text": "#1D2129", "muted": "#5A6270", "disabled": "#9AA1AD",
    "accent": "#C9500F", "on_accent": "#FFFFFF", "danger": "#C22F3D",
    "lane": "#ECEEF2", "lane_alt": "#E4E7EC",
    "video": "#3E6C9E", "image": "#75569E", "audio": "#2F7D68", "text_clip": "#8F6120",
    "clip_text": "#FFFFFF", "wave": "#B4EBDB",
}  # fmt: skip

_current = DARK


def color(name: str) -> QColor:
    return QColor(_current[name])


def apply_theme(app: QApplication, name: str) -> None:
    global _current
    _current = LIGHT if name == "light" else DARK
    app.setStyle("Fusion")
    palette = QPalette()
    roles = QPalette.ColorRole
    for role, key in {
        roles.Window: "panel", roles.WindowText: "text", roles.Base: "bg", roles.AlternateBase: "panel",
        roles.Text: "text", roles.Button: "raised", roles.ButtonText: "text",
        roles.Highlight: "accent", roles.HighlightedText: "on_accent",
        roles.ToolTipBase: "raised", roles.ToolTipText: "text", roles.PlaceholderText: "muted",
        roles.Link: "accent",
    }.items():  # fmt: skip
        palette.setColor(role, QColor(_current[key]))
    for role in (roles.WindowText, roles.Text, roles.ButtonText):
        palette.setColor(QPalette.ColorGroup.Disabled, role, QColor(_current["disabled"]))
    app.setPalette(palette)
    sheet = asset_path("theme/app.qss").read_text(encoding="utf-8")
    sheet = sheet.replace("$ASSETS", asset_path("theme").as_posix())
    for key in sorted(_current, key=len, reverse=True):
        sheet = sheet.replace("@" + key, _current[key])
    app.setStyleSheet(sheet)


# Glyphs from Segoe MDL2 Assets, which ships with Windows 10 and 11.
GLYPHS = {
    "play": "\ue768", "pause": "\ue769", "stop": "\ue71a", "prev": "\ue892", "next": "\ue893",
    "loop": "\ue8ee", "split": "\ue8c6", "delete": "\ue74d", "zoom_in": "\ue8a3",
    "zoom_out": "\ue71f", "fit": "\ue9a6", "undo": "\ue7a7", "redo": "\ue7a6", "add": "\ue710",
    "import": "\ue8b5", "save": "\ue74e", "open": "\ue8e5", "new": "\ue7c3", "export": "\uede1",
    "volume": "\ue767", "mute": "\ue74f", "lock": "\ue72e", "unlock": "\ue785",
    "visible": "\ue7b3", "hidden": "\ued1a", "text": "\ue8d2",
    "video": "\ue714", "audio": "\ue8d6", "image": "\ue8b9", "offline": "\ue7ba",
}  # fmt: skip


def icon(name: str, tint: str = "text") -> QIcon:
    """Icon drawn from the Windows symbol font in the theme's colours."""
    result = QIcon()
    font = QFont("Segoe MDL2 Assets")
    for mode, key in ((QIcon.Mode.Normal, tint), (QIcon.Mode.Disabled, "disabled")):
        for size in (16, 24, 32, 48):  # sharp at 100 to 200 percent scaling
            pixmap = QPixmap(size, size)
            pixmap.fill(Qt.GlobalColor.transparent)
            painter = QPainter(pixmap)
            painter.setRenderHint(QPainter.RenderHint.TextAntialiasing)
            font.setPixelSize(size)
            painter.setFont(font)
            painter.setPen(color(key))
            painter.drawText(QRectF(0, 0, size, size), Qt.AlignmentFlag.AlignCenter, GLYPHS[name])
            painter.end()
            result.addPixmap(pixmap, mode)
    return result

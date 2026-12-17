"""The single table of keyboard shortcuts (PRD section 8)."""

from __future__ import annotations

# action id -> (key sequences, description)
SHORTCUTS: dict[str, tuple[tuple[str, ...], str]] = {
    "play": (("Space",), "Play or pause"),
    "reverse": (("J",), "Play in reverse; press again to go faster"),
    "pause": (("K",), "Stop shuttling"),
    "forward": (("L",), "Play forward; press again to go faster"),
    "prev_frame": (("Left", ","), "Previous frame"),
    "next_frame": (("Right", "."), "Next frame"),
    "prev_second": (("Shift+Left",), "Back one second"),
    "next_second": (("Shift+Right",), "Forward one second"),
    "go_start": (("Home",), "Go to start"),
    "go_end": (("End",), "Go to end"),
    "split": (("S",), "Split at playhead"),
    "delete": (("Delete",), "Delete clip, leaving a gap"),
    "ripple_delete": (("Shift+Delete",), "Delete clip and close the gap"),
    "undo": (("Ctrl+Z",), "Undo"),
    "redo": (("Ctrl+Y", "Ctrl+Shift+Z"), "Redo"),
    "select_all": (("Ctrl+A",), "Select all clips"),
    "new": (("Ctrl+N",), "New project"),
    "open": (("Ctrl+O",), "Open project"),
    "save": (("Ctrl+S",), "Save project"),
    "save_as": (("Ctrl+Shift+S",), "Save project as"),
    "import": (("Ctrl+I",), "Import media"),
    "export": (("Ctrl+E",), "Export video"),
    "snap": (("N",), "Turn snapping on or off"),
    "zoom_in": (("+", "="), "Zoom in on the timeline"),
    "zoom_out": (("-",), "Zoom out of the timeline"),
    "shortcuts": (("F1",), "Show keyboard shortcuts"),
}

"""Media bin: imported files with thumbnails, filtering, relinking and drag to timeline."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QByteArray, QMimeData, QSize, Qt, Signal
from PySide6.QtGui import QDrag, QIcon, QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView, QComboBox, QFileDialog, QHBoxLayout, QLabel, QLineEdit, QListWidget,
    QListWidgetItem, QMenu, QMessageBox, QPushButton, QVBoxLayout, QWidget,
)  # fmt: skip

from ..commands.project_cmds import RemoveAsset
from ..controllers.project_controller import ProjectController
from ..domain.model import Asset
from ..services.ffprobe import AUDIO_EXT, IMAGE_EXT, SUPPORTED_EXT, VIDEO_EXT
from . import theme
from .timeline.canvas import ASSET_MIME

KINDS = {"All media": None, "Video": "video", "Audio": "audio", "Images": "image"}
SORTS = {
    "Name": lambda a: a.name.lower(),
    "Type": lambda a: (a.kind, a.name.lower()),
    "Duration": lambda a: (a.duration or 0, a.name.lower()),
}
ID_ROLE = Qt.ItemDataRole.UserRole


def file_filter(extensions: set[str]) -> str:
    return " ".join(f"*{e}" for e in sorted(extensions))


def format_length(asset: Asset) -> str:
    if asset.duration is None:
        return ""
    total = round(float(asset.duration))
    return f"{total // 60}:{total % 60:02d}"


def describe(asset: Asset) -> str:
    size = f"{asset.width}×{asset.height}" if asset.width else ""
    return " · ".join(p for p in (format_length(asset), size, (asset.codec or "").upper()) if p)


class _AssetList(QListWidget):
    def startDrag(self, actions) -> None:
        ids = [i.data(ID_ROLE) for i in self.selectedItems() if i.data(ID_ROLE)]
        if not ids:
            return
        mime = QMimeData()
        mime.setData(ASSET_MIME, QByteArray(",".join(ids).encode()))
        drag = QDrag(self)
        drag.setMimeData(mime)
        drag.setPixmap(self.selectedItems()[0].icon().pixmap(96, 54))
        drag.exec(Qt.DropAction.CopyAction)


class BinPanel(QWidget):
    files_dropped = Signal(list)

    def __init__(self, controller: ProjectController) -> None:
        super().__init__()
        self.controller = controller
        self.setAcceptDrops(True)
        self.search = QLineEdit(placeholderText="Filter by name", clearButtonEnabled=True)
        self.kind = QComboBox()
        self.kind.addItems(list(KINDS))
        self.kind.setAccessibleName("Filter by type")
        self.sort = QComboBox(toolTip="Sort by")
        self.sort.addItems(list(SORTS))
        self.sort.setAccessibleName("Sort by")
        self.list = _AssetList()
        self.list.setIconSize(QSize(96, 54))
        self.list.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.list.setDragEnabled(True)
        self.list.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.hint = QLabel("Drop video, audio or image files here,\nor press Ctrl+I to import.")
        self.hint.setObjectName("hint")
        self.hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.import_button = QPushButton("Import media…")
        row = QHBoxLayout()
        row.addWidget(self.kind, 1)
        row.addWidget(self.sort, 1)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.addWidget(self.search)
        layout.addLayout(row)
        layout.addWidget(self.hint, 1)
        layout.addWidget(self.list, 1)
        layout.addWidget(self.import_button)

        self.search.textChanged.connect(self.refresh)
        self.kind.currentTextChanged.connect(self.refresh)
        self.sort.currentTextChanged.connect(self.refresh)
        self.import_button.clicked.connect(self.choose_files)
        self.list.itemDoubleClicked.connect(self._append)
        self.list.customContextMenuRequested.connect(self._menu)
        self.files_dropped.connect(controller.import_files)
        controller.project_opened.connect(self.refresh)
        controller.media_changed.connect(self.refresh)

    def choose_files(self) -> None:
        paths, _ = QFileDialog.getOpenFileNames(
            self, "Import media", "", f"Media files ({file_filter(SUPPORTED_EXT)});;All files (*.*)"
        )
        if paths:
            self.controller.import_files(paths)

    def refresh(self) -> None:
        project = self.controller.project
        if project is None:
            return
        selected = {i.data(ID_ROLE) for i in self.list.selectedItems()}
        scroll = self.list.verticalScrollBar().value()
        self.list.clear()
        wanted, text = KINDS[self.kind.currentText()], self.search.text().lower()
        assets = [
            a for a in project.assets.values()
            if (wanted is None or a.kind == wanted) and text in a.name.lower()
        ]  # fmt: skip
        for asset in sorted(assets, key=SORTS[self.sort.currentText()]):
            self._add_item(asset, asset.id in selected)
        for path in self.controller.pending.values():
            item = QListWidgetItem(f"{Path(path).name}\nReading file…")
            item.setFlags(Qt.ItemFlag.NoItemFlags)
            item.setIcon(theme.icon("import", "muted"))
            self.list.addItem(item)
        self.list.verticalScrollBar().setValue(scroll)
        empty = not project.assets and not self.controller.pending
        self.hint.setVisible(empty)
        self.list.setVisible(not empty)

    def _add_item(self, asset: Asset, selected: bool) -> None:
        offline = asset.id in self.controller.offline
        details = "Offline. Right-click to relink." if offline else describe(asset)
        item = QListWidgetItem(f"{asset.name}\n{details}")
        item.setData(ID_ROLE, asset.id)
        item.setToolTip(asset.path)
        if offline:
            item.setIcon(theme.icon("offline", "danger"))
            item.setForeground(theme.color("danger"))
        elif thumb := self.controller.thumbnail(asset):
            item.setIcon(QIcon(QPixmap(thumb)))
        else:
            item.setIcon(theme.icon(asset.kind, "muted"))
        self.list.addItem(item)
        item.setSelected(selected)

    def _append(self, item: QListWidgetItem) -> None:
        if asset_id := item.data(ID_ROLE):
            self.controller.append_asset(asset_id)

    def add_selected_to_timeline(self) -> None:
        for item in self.list.selectedItems():
            self._append(item)

    def _menu(self, pos) -> None:
        item = self.list.itemAt(pos)
        asset_id = item.data(ID_ROLE) if item else None
        menu = QMenu(self)
        if asset_id:
            menu.addAction("Add to timeline", self.add_selected_to_timeline)
            menu.addAction("Relink…", lambda: self.relink(asset_id))
            menu.addAction("Remove from bin", self.remove_selected)
        else:
            menu.addAction("Import media…", self.choose_files)
        menu.exec(self.list.mapToGlobal(pos))

    def relink(self, asset_id: str) -> None:
        asset = self.controller.project.assets[asset_id]
        extensions = {"video": VIDEO_EXT, "audio": AUDIO_EXT, "image": IMAGE_EXT}[asset.kind]
        path, _ = QFileDialog.getOpenFileName(
            self, f"Find {asset.name}", "", f"{asset.kind.capitalize()} files ({file_filter(extensions)})"
        )
        if path:
            self.controller.relink(asset_id, path)

    def remove_selected(self) -> None:
        for item in self.list.selectedItems():
            command = RemoveAsset(item.data(ID_ROLE))
            problem = self.controller.can_execute(command)
            if problem:
                QMessageBox.information(self, "Media in use", problem)
            else:
                self.controller.execute(RemoveAsset(command.asset_id))

    # --- files dropped from Explorer --------------------------------------

    def dragEnterEvent(self, event) -> None:
        if self.controller.project and event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event) -> None:
        paths = [u.toLocalFile() for u in event.mimeData().urls() if u.isLocalFile()]
        if paths:
            self.files_dropped.emit(paths)
            event.acceptProposedAction()

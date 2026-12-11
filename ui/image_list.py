from PySide6.QtWidgets import QListWidget, QListWidgetItem
from PySide6.QtCore import Qt, Signal

class ImageList(QListWidget):
    image_selected = Signal(str)

    def __init__(self):
        super().__init__()
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setResizeMode(QListWidget.ResizeMode.Adjust)
        self.setTextElideMode(Qt.TextElideMode.ElideMiddle)
        self.itemClicked.connect(self._on_item_clicked)

    def add_image(self, filename: str, path: str, index=None):
        item = QListWidgetItem(filename)
        item.setToolTip(filename)
        item.setData(100, path)
        self.insertItem(self.count() if index is None else index, item)

    def _on_item_clicked(self, item):
        path = item.data(100)
        self.image_selected.emit(path)

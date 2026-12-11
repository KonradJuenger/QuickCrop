import os
import sys

from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import QApplication

from core.paths import get_resource_path
from ui.main_window import MainWindow


def _load_stylesheet() -> str:
    style_path = get_resource_path("styles/quickcrop.qss")
    if not os.path.exists(style_path):
        return ""

    with open(style_path, "r", encoding="utf-8") as f:
        return f.read()


def _configure_appearance(app):
    app.setStyle("Fusion")
    palette = app.style().standardPalette()
    colors = {
        QPalette.ColorRole.Window: "#eeeeee",
        QPalette.ColorRole.WindowText: "#262626",
        QPalette.ColorRole.Base: "#fcfcfc",
        QPalette.ColorRole.AlternateBase: "#f2f2f2",
        QPalette.ColorRole.Text: "#262626",
        QPalette.ColorRole.Button: "#f8f8f8",
        QPalette.ColorRole.ButtonText: "#262626",
        QPalette.ColorRole.ToolTipBase: "#353535",
        QPalette.ColorRole.ToolTipText: "#ffffff",
        QPalette.ColorRole.Highlight: "#4a4a4a",
        QPalette.ColorRole.HighlightedText: "#ffffff",
        QPalette.ColorRole.Accent: "#666666",
        QPalette.ColorRole.Link: "#373737",
        QPalette.ColorRole.LinkVisited: "#515151",
        QPalette.ColorRole.PlaceholderText: "#686868",
    }
    for role, color in colors.items():
        palette.setColor(role, QColor(color))
    for role in (QPalette.ColorRole.WindowText, QPalette.ColorRole.Text, QPalette.ColorRole.ButtonText):
        palette.setColor(QPalette.ColorGroup.Disabled, role, QColor("#707070"))
    app.setPalette(palette)
    app.setStyleSheet(_load_stylesheet())


def main():
    app = QApplication(sys.argv)
    _configure_appearance(app)
    window = MainWindow()
    window.show()
    sys.exit(app.exec())

if __name__ == "__main__":
    main()

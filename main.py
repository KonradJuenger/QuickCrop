import sys
import os
from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import QApplication
from ui.main_window import MainWindow
from core.paths import get_resource_path


def _load_stylesheet() -> str:
    style_path = get_resource_path("styles/quickcrop.qss")
    if not os.path.exists(style_path):
        return ""

    with open(style_path, "r", encoding="utf-8") as f:
        return f.read()

def main():
    app = QApplication(sys.argv)
    palette = app.palette()
    palette.setColor(QPalette.ColorRole.Accent, QColor("#858585"))
    palette.setColor(QPalette.ColorRole.Highlight, QColor("#383838"))
    palette.setColor(QPalette.ColorRole.HighlightedText, QColor("#ffffff"))
    app.setPalette(palette)
    stylesheet = _load_stylesheet()
    if stylesheet:
        app.setStyleSheet(stylesheet)
    window = MainWindow()
    window.show()
    sys.exit(app.exec())

if __name__ == "__main__":
    main()

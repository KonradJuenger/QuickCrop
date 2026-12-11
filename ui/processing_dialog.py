import os

from PySide6.QtCore import Qt, QThread, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QTextCursor
from PySide6.QtWidgets import (
    QDialog, QHBoxLayout, QLabel, QMessageBox, QPlainTextEdit, QProgressBar, QPushButton, QVBoxLayout,
)

from core.processor import export_image


class ProcessingWorker(QThread):
    file_started = Signal(str)
    file_finished = Signal(str, str)

    def __init__(self, tasks, options):
        super().__init__()
        self.tasks = tasks
        self.options = options

    def run(self):
        reserved_names = {os.path.basename(task["output_path"]).casefold() for task in self.tasks}
        for task in self.tasks:
            if self.isInterruptionRequested():
                break

            filename = os.path.basename(task["output_path"])
            self.file_started.emit(filename)
            try:
                export_image(**task, **self.options, reserved_names=reserved_names)
            except Exception as error:
                reason = error.strerror if isinstance(error, OSError) and error.strerror else str(error)
                self.file_finished.emit(filename, reason or type(error).__name__)
            else:
                self.file_finished.emit(filename, "")


class ProcessingDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Export Images")
        self.setMinimumWidth(420)
        self.resize(500, 180)
        self.setModal(True)
        self.setWindowFlag(Qt.WindowType.WindowCloseButtonHint, False)

        self.worker = None
        self.output_dir = ""
        self.exported = 0
        self.failures = 0
        self.stopping = False

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(8)

        self.label = QLabel("Preparing export…")
        self.label.setTextFormat(Qt.TextFormat.PlainText)
        self.label.setWordWrap(True)
        title_font = self.label.font()
        title_font.setBold(True)
        self.label.setFont(title_font)
        layout.addWidget(self.label)

        self.status_label = QLabel()
        layout.addWidget(self.status_label)

        self.destination = QLabel()
        self.destination.setTextFormat(Qt.TextFormat.PlainText)
        self.destination.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.destination.setWordWrap(True)
        layout.addWidget(self.destination)

        self.progress_bar = QProgressBar()
        self.progress_bar.setAccessibleName("Export progress")
        self.progress_bar.setTextVisible(False)
        layout.addWidget(self.progress_bar)

        self.failure_details = QPlainTextEdit()
        self.failure_details.setAccessibleName("Failed files and reasons")
        self.failure_details.setReadOnly(True)
        self.failure_details.setMaximumHeight(140)
        self.failure_details.hide()
        layout.addWidget(self.failure_details)
        layout.addStretch()

        buttons = QHBoxLayout()
        layout.addLayout(buttons)

        self.website_btn = QPushButton("Visit JÜNGERKÜHN")
        self.website_btn.setProperty("quiet", True)
        self.website_btn.hide()
        self.website_btn.clicked.connect(lambda: QDesktopServices.openUrl(QUrl("https://juengerkuehn.com/")))
        buttons.addWidget(self.website_btn)
        buttons.addStretch()

        self.cancel_btn = QPushButton("Cancel")
        self.cancel_btn.clicked.connect(self.reject)
        buttons.addWidget(self.cancel_btn)

        self.close_btn = QPushButton("Close")
        self.close_btn.clicked.connect(self.accept)
        self.close_btn.setEnabled(False)
        self.close_btn.hide()
        buttons.addWidget(self.close_btn)

        self.open_folder_btn = QPushButton("Open output folder")
        self.open_folder_btn.setProperty("primary", True)
        self.open_folder_btn.hide()
        self.open_folder_btn.clicked.connect(self.open_output_folder)
        buttons.addWidget(self.open_folder_btn)

    def start_processing(self, tasks, output_dir, **options):
        self.output_dir = output_dir
        self.destination.setText(os.path.normpath(output_dir))
        self.progress_bar.setRange(0, len(tasks))
        self.progress_bar.setValue(0)
        self._update_count()

        self.worker = ProcessingWorker(tasks, options)
        self.worker.file_started.connect(self._on_file_started)
        self.worker.file_finished.connect(self._on_file_finished)
        self.worker.finished.connect(self._on_finished)
        self.worker.start()

    def _on_file_started(self, filename):
        if not self.stopping:
            self.label.setText(f"Exporting {filename}")

    def _on_file_finished(self, filename, reason):
        if reason:
            self.failures += 1
            self.failure_details.appendPlainText(f"{filename}\n{reason}\n")
        else:
            self.exported += 1
        self.progress_bar.setValue(self.exported + self.failures)
        self._update_count()

    def _update_count(self):
        total = self.progress_bar.maximum()
        summary = f"{self.exported} of {total} exported"
        if self.failures:
            summary += f" · {self.failures} failed"
        self.status_label.setText(summary)

    def _on_finished(self):
        remaining = self.progress_bar.maximum() - self.progress_bar.value()
        if remaining:
            self.label.setText("Export stopped")
            self.status_label.setText(f"{self.status_label.text()} · {remaining} remaining")
        elif self.failures:
            self.label.setText("Export finished with errors" if self.exported else "Export failed")
        else:
            self.label.setText("Export complete")

        self.progress_bar.hide()
        self.failure_details.setVisible(bool(self.failures))
        self.failure_details.moveCursor(QTextCursor.MoveOperation.Start)
        self.cancel_btn.hide()
        self.close_btn.show()
        self.close_btn.setEnabled(True)
        self.close_btn.setFocus()
        self.open_folder_btn.setVisible(bool(self.exported))
        self.website_btn.setVisible(bool(self.exported))
        self.adjustSize()

    def open_output_folder(self):
        if not QDesktopServices.openUrl(QUrl.fromLocalFile(os.path.abspath(self.output_dir))):
            QMessageBox.warning(self, "Could not open output folder", self.output_dir)

    def reject(self):
        if self.worker and not self.close_btn.isEnabled():
            self.stopping = True
            self.worker.requestInterruption()
            self.cancel_btn.setEnabled(False)
            self.label.setText("Stopping after the current file…")
            return
        super().reject()

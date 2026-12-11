from PySide6.QtCore import QObject, QThreadPool, Signal
from PySide6.QtGui import QImage

from ui.image_loader_worker import PREVIEW_MAX_DIM, ImageLoaderWorker


class ImageCache(QObject):
    image_ready = Signal(str, QImage, bool)
    load_failed = Signal(str)

    def __init__(self, preview_window=2):
        super().__init__()
        self.preview_window = preview_window
        self.images = {}
        self.errors = {}
        self.wanted_paths = ()
        self.active_workers = {}
        self.thread_pool = QThreadPool(self)
        self.thread_pool.setMaxThreadCount(2)

    def get_image(self, path):
        return self.images.get(path, (None, False))

    def update_window(self, idx, all_paths):
        start = max(0, idx - self.preview_window)
        stop = min(len(all_paths), idx + self.preview_window + 1)
        nearby = sorted(range(start, stop), key=lambda index: (abs(index - idx), -index))
        self.wanted_paths = tuple(dict.fromkeys(all_paths[index] for index in nearby))
        self.images = {path: value for path, value in self.images.items() if path in self.wanted_paths}
        self.errors = {path: error for path, error in self.errors.items() if path in self.wanted_paths}
        self._load_nearby()

    def _load_nearby(self):
        # Give the first visible preview priority on a cold load.
        paths = self.wanted_paths if self.images else self.wanted_paths[:1]
        for path in paths:
            if len(self.active_workers) >= self.thread_pool.maxThreadCount():
                break
            if path in self.images or path in self.active_workers:
                continue
            worker = ImageLoaderWorker(path, PREVIEW_MAX_DIM)
            self.active_workers[path] = worker
            worker.signals.finished.connect(self._on_load_finished)
            worker.signals.error.connect(self._on_load_error)
            self.thread_pool.start(worker)

    def _on_load_finished(self, path, image, full_quality):
        del self.active_workers[path]
        if path in self.wanted_paths:
            self.images[path] = (image, full_quality)
            self.image_ready.emit(path, image, full_quality)
        self._load_nearby()

    def _on_load_error(self, path, error):
        del self.active_workers[path]
        if path in self.wanted_paths:
            self.images[path] = (None, False)
            self.errors[path] = error
            self.load_failed.emit(path)
        print(f"Error loading {path}: {error}")
        self._load_nearby()

    def clear(self):
        self.images.clear()
        self.errors.clear()
        self.wanted_paths = ()

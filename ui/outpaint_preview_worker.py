from PySide6.QtCore import QObject, QRunnable, Signal
from PySide6.QtGui import QImage

from ui.image_loader_worker import image_from_qimage


class OutpaintPreviewSignals(QObject):
    finished = Signal(QImage, object)
    failed = Signal(str)


class OutpaintPreviewWorker(QRunnable):
    def __init__(self, entry, state, image, fill):
        super().__init__()
        self.entry = entry
        self.state = state
        self.image = image
        self.fill = fill
        self.signals = OutpaintPreviewSignals()

    def run(self):
        try:
            from core.outpaint import crop_with_extension
            from core.processor import export_geometry, transform_image

            _, normalized_crop, (rotation, flip_h, flip_v), model_path = self.state
            image = image_from_qimage(self.image)
            original_size = image.size
            image = transform_image(image, rotation, flip_h, flip_v)
            box, size = export_geometry(image.size, normalized_crop, False, 0, "Width", allow_outside=True)
            scale = min(1.0, 1280 / max(size))
            size = tuple(max(1, round(dimension * scale)) for dimension in size)
            preview, fill = crop_with_extension(image, box, size, original_size, rotation, model_path, self.fill)
            rgba = preview.convert("RGBA")
            output = QImage(rgba.tobytes(), rgba.width, rgba.height, rgba.width * 4,
                            QImage.Format.Format_RGBA8888).copy()
            output.setColorSpace(self.image.colorSpace())
        except Exception as error:
            self.signals.failed.emit(str(error))
        else:
            self.signals.finished.emit(output, fill)

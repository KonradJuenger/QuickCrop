import os
from functools import lru_cache

from PySide6.QtCore import QObject, QRunnable, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QImage, QPainter, QTransform

from core.processor import export_geometry
from ui.image_loader_worker import PREVIEW_MAX_DIM, read_display_image

THUMBNAIL_SOURCE_SIZE = 768


@lru_cache(maxsize=24)
def _thumbnail_source(path, _revision):
    image, _ = read_display_image(path, THUMBNAIL_SOURCE_SIZE)
    if image.depth() > 32:
        image = image.convertToFormat(QImage.Format.Format_ARGB32)
    return image


class LoaderSignals(QObject):
    finished = Signal(str, QImage)


class ThumbnailLoader(QRunnable):
    def __init__(self, path, entry_id, size, crop_rect, rotation, flip_h, flip_v, outpaint=False, image=None):
        super().__init__()
        self.path = path
        self.entry_id = entry_id
        self.size = size
        self.crop_rect = crop_rect
        self.rotation = rotation
        self.flip_h = flip_h
        self.flip_v = flip_v
        self.outpaint = outpaint
        self.image = image
        self.superseded = False
        self.signals = LoaderSignals()

    def run(self):
        if self.superseded:
            return
        try:
            image = self.image
            if image is None:
                max_dim = min(PREVIEW_MAX_DIM, max(THUMBNAIL_SOURCE_SIZE, max(self.size) * 2))
                if max_dim == THUMBNAIL_SOURCE_SIZE:
                    stat = os.stat(self.path)
                    image = _thumbnail_source(self.path, (stat.st_mtime_ns, stat.st_size))
                else:
                    image, _ = read_display_image(self.path, max_dim)

            if self.flip_h or self.flip_v or self.rotation:
                transform = QTransform()
                transform.scale(-1 if self.flip_h else 1, -1 if self.flip_v else 1)
                transform.rotate(self.rotation)
                image = image.transformed(transform, Qt.TransformationMode.SmoothTransformation)

            target = QSize(self.size[0] * 2, self.size[1] * 2)
            if self.crop_rect:
                try:
                    (left, top, _, _), (width, height) = export_geometry(
                        image.size().toTuple(), self.crop_rect, False, 0, "Width", allow_outside=self.outpaint
                    )
                    if self.outpaint:
                        result = QImage(target, QImage.Format.Format_ARGB32_Premultiplied)
                        result.fill(Qt.GlobalColor.transparent)
                        scale_x, scale_y = target.width() / width, target.height() / height
                        painter = QPainter(result)
                        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
                        painter.drawImage(QRectF(-left * scale_x, -top * scale_y,
                                                 image.width() * scale_x, image.height() * scale_y),
                                          image, QRectF(image.rect()))
                        painter.end()
                        self.signals.finished.emit(self.entry_id, result)
                        return
                    image = image.copy(left, top, width, height)
                except (OverflowError, ValueError):
                    pass

            width, height = image.size().toTuple()
            crop_width = min(width, max(1, round(height * target.width() / target.height())))
            crop_height = min(height, max(1, round(width * target.height() / target.width())))
            image = image.copy((width - crop_width) // 2, (height - crop_height) // 2, crop_width, crop_height)
            image = image.scaled(target, Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation)
        except Exception as error:
            print(f"Thumbnail error: {error}")
            image = QImage()
        self.signals.finished.emit(self.entry_id, image)

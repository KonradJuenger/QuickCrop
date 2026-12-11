from PIL import Image, ImageOps
from PySide6.QtCore import QObject, QRunnable, QSize, Signal
from PySide6.QtGui import QColorSpace, QImage, QImageIOHandler, QImageReader


PREVIEW_MAX_DIM = 2048


def image_from_qimage(image):
    mode = "RGBA" if image.hasAlphaChannel() else "RGB"
    fmt = QImage.Format.Format_RGBA8888 if mode == "RGBA" else QImage.Format.Format_RGB888
    image = image.convertToFormat(fmt)
    return Image.frombytes(mode, image.size().toTuple(), image.constBits(), "raw", mode, image.bytesPerLine())


def read_display_image(path, max_dim):
    """Read an upright image bounded to the requested display size."""
    reader = QImageReader(path)
    reader.setAutoTransform(True)
    size = reader.size()
    longest_side = max(size.width(), size.height())
    scaled = longest_side > max_dim
    if not scaled or reader.supportsOption(QImageIOHandler.ImageOption.ScaledSize):
        if scaled:
            scale = max_dim / longest_side
            reader.setScaledSize(QSize(max(1, round(size.width() * scale)),
                                       max(1, round(size.height() * scale))))
        image = reader.read()
        if not image.isNull():
            return image, not scaled

    # PNG and TIFF handlers can need a full allocation before Qt can scale them.
    with Image.open(path) as source:
        full_quality = max(source.size) <= max_dim
        source.thumbnail((max_dim, max_dim), Image.Resampling.BILINEAR)
        ImageOps.exif_transpose(source, in_place=True)
        if source.mode.startswith("I;16"):
            pixels = source.convert("I;16")
            channels, fmt = 2, QImage.Format.Format_Grayscale16
        elif source.has_transparency_data:
            pixels = source.convert("RGBA")
            channels, fmt = 4, QImage.Format.Format_RGBA8888
        else:
            pixels = source if source.mode == "L" else source.convert("RGB")
            channels, fmt = (1, QImage.Format.Format_Grayscale8) if pixels.mode == "L" else (3, QImage.Format.Format_RGB888)
        image = QImage(pixels.tobytes(), pixels.width, pixels.height, pixels.width * channels, fmt).copy()
        profile = source.info.get("icc_profile")
        if profile and source.mode != "CMYK":
            image.setColorSpace(QColorSpace.fromIccProfile(profile))
        return image, full_quality


class LoaderSignals(QObject):
    finished = Signal(str, QImage, bool)
    error = Signal(str, str)


class ImageLoaderWorker(QRunnable):
    def __init__(self, path, max_dim):
        super().__init__()
        self.path = path
        self.max_dim = max_dim
        self.signals = LoaderSignals()

    def run(self):
        try:
            image, full_quality = read_display_image(self.path, self.max_dim)
        except Exception as error:
            self.signals.error.emit(self.path, str(error))
        else:
            self.signals.finished.emit(self.path, image, full_quality)

from dataclasses import dataclass

from PIL import Image, ImageOps
from PySide6.QtCore import QObject, QRunnable, Signal
from ui.image_loader_worker import PREVIEW_MAX_DIM, image_from_qimage, read_display_image


@dataclass(frozen=True)
class InpaintResult:
    display_path: str
    full_path: str | None = None
    pending_polygons: tuple = ()


class InpaintSignals(QObject):
    finished = Signal(object)
    failed = Signal(str)


class InpaintWorker(QRunnable):
    def __init__(self, source_path, previous, points, destination, fast_preview, preview_image, model_path=None):
        super().__init__()
        self.source_path = source_path
        self.previous = previous
        self.points = points
        self.destination = destination
        self.fast_preview = fast_preview
        self.preview_image = preview_image
        self.model_path = model_path
        self.signals = InpaintSignals()

    def run(self):
        try:
            from core.inpaint import apply_inpaint

            if self.model_path:
                from core.lama import SUPPORTED_MODES, generate_fill

                with Image.open(self.source_path) as source:
                    if source.mode not in SUPPORTED_MODES:
                        raise ValueError("LaMa supports 8-bit RGB and grayscale images. Select OpenCV for this image.")

            full_path = self.previous.full_path if self.previous else None
            pending = self.previous.pending_polygons if self.previous else ()
            if self.fast_preview:
                preview = self.preview_image
                if preview is None:
                    path = self.previous.display_path if self.previous else self.source_path
                    preview, _ = read_display_image(path, PREVIEW_MAX_DIM)
                image = image_from_qimage(preview)
                profile = preview.colorSpace().iccProfile().data()
            else:
                with Image.open(full_path or self.source_path) as source:
                    image = ImageOps.exif_transpose(source)
                profile = image.info.get("icc_profile")
                for edit in pending:
                    image = apply_inpaint(image, edit)

            edit = generate_fill(image, self.points, self.model_path) if self.model_path else self.points
            image = apply_inpaint(image, edit)
            if self.fast_preview:
                result = InpaintResult(self.destination, full_path, (*pending, edit))
            else:
                result = InpaintResult(self.destination, self.destination)

            image.save(self.destination, compression="tiff_deflate", icc_profile=profile)
            if not self.fast_preview and max(image.size) > PREVIEW_MAX_DIM:
                preview_path = self.destination.removesuffix(".tif") + "-preview.tif"
                image.thumbnail((PREVIEW_MAX_DIM, PREVIEW_MAX_DIM), Image.Resampling.BILINEAR)
                image.save(preview_path, compression="tiff_deflate", icc_profile=profile)
                result = InpaintResult(preview_path, self.destination)
        except Exception as error:
            self.signals.failed.emit(str(error))
        else:
            self.signals.finished.emit(result)

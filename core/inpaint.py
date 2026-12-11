from dataclasses import dataclass

import cv2
import numpy as np
from PIL import Image


@dataclass(frozen=True)
class GeneratedFill:
    points: tuple
    pixels: Image.Image


def polygon_vertices(size, points):
    polygon = np.asarray(points, dtype=np.float64)
    if cv2.contourArea(polygon.astype(np.float32)) == 0:
        raise ValueError("Select an area with at least three non-collinear points.")
    return np.rint(polygon * (np.asarray(size) - 1)).astype(np.int32)


def apply_inpaint(image, points):
    """Apply a polygon or a previously generated fill in upright image coordinates."""
    if image.mode in ("1", "P") or "transparency" in image.info:
        image = image.convert("RGBA" if image.has_transparency_data else "RGB")

    if isinstance(points, GeneratedFill):
        vertices = polygon_vertices(image.size, points.points)
        x, y, width, height = cv2.boundingRect(vertices)
        mask = np.zeros((height, width), dtype=np.uint8)
        cv2.fillPoly(mask, [vertices - np.array([x, y], dtype=np.int32)], 255)
        patch = points.pixels.resize((width, height), Image.Resampling.BICUBIC).convert(image.mode)
        if image.mode in ("RGBA", "LA"):
            patch.putalpha(image.crop((x, y, x + width, y + height)).getchannel("A"))
        image.paste(patch, (x, y), Image.fromarray(mask))
        return image

    radius = 3
    # Telea's rounded updates can brighten a fill as the mask gets larger.
    method = cv2.INPAINT_NS
    vertices = polygon_vertices(image.size, points)

    x, y, width, height = cv2.boundingRect(vertices)
    margin = radius + 2
    left, top = max(x - margin, 0), max(y - margin, 0)
    right = min(x + width + margin, image.width)
    bottom = min(y + height + margin, image.height)
    box = (left, top, right, bottom)
    mask = np.zeros((bottom - top, right - left), dtype=np.uint8)
    cv2.fillPoly(mask, [vertices - np.array([left, top], dtype=np.int32)], 255)
    if mask.all():
        raise ValueError("Leave some of the image outside the selection for Inpaint to sample.")

    patch = image.crop(box)

    def restore_channel(channel):
        pixels = np.asarray(channel)
        input_type = {
            "u": np.uint16 if pixels.itemsize == 2 else np.uint8,
            "i": np.float32,
            "f": np.float32,
        }[pixels.dtype.kind]
        result = cv2.inpaint(pixels.astype(input_type, copy=False), mask, radius, method)
        restored = pixels.copy()
        np.copyto(restored, result, where=mask != 0, casting="unsafe")
        return Image.fromarray(restored)

    if patch.mode in ("RGB", "RGBA"):
        pixels = np.asarray(patch.convert("RGB"))
        alpha = patch.getchannel("A") if patch.mode == "RGBA" else None
        patch = Image.fromarray(cv2.inpaint(pixels, mask, radius, method))
        if alpha is not None:
            patch.putalpha(restore_channel(alpha))
    elif len(patch.getbands()) == 1:
        patch = restore_channel(patch)
    else:
        patch = Image.merge(patch.mode, [restore_channel(band) for band in patch.split()])

    image.paste(patch, (left, top))
    return image

import math

import cv2
import numpy as np
from PIL import Image, ImageOps

from core.lama import MODEL_SIZE, predict_fill


def _local_average(values, valid):
    weight = valid[..., None]
    samples = np.concatenate((values * weight, weight), axis=-1).astype(np.float32)
    blurred = cv2.GaussianBlur(samples, (0, 0), 8)
    return blurred[..., :-1] / np.maximum(blurred[..., -1:], 1e-6)


def _generate_extension(image, box, footprint, model_path):
    left, top, right, bottom = box
    margin = max(1, round(min(right - left, bottom - top) * 0.2))
    # Give the model real context outside the crop, especially when it clips an image edge.
    x0 = min(left, max(0, left - max(margin, right - image.width)))
    y0 = min(top, max(0, top - max(margin, bottom - image.height)))
    x1 = max(right, min(image.width, right + max(margin, -left)))
    y1 = max(bottom, min(image.height, bottom + max(margin, -top)))
    scale = MODEL_SIZE / max(x1 - x0, y1 - y0)
    width = max(1, round((x1 - x0) * scale))
    height = max(1, round((y1 - y0) * scale))
    sx, sy = width / (x1 - x0), height / (y1 - y0)
    overlap = max(0, x0), max(0, y0), min(image.width, x1), min(image.height, y1)
    ox, oy, oright, obottom = overlap
    px, py = round((ox - x0) * sx), round((oy - y0) * sy)
    pr, pb = round((oright - x0) * sx), round((obottom - y0) * sy)
    if px >= pr or py >= pb:
        raise ValueError("Keep more of the original image inside the crop for the fill to use.")

    sample_size = pr - px, pb - py
    resample = Image.Resampling.BOX if footprint is not None else Image.Resampling.LANCZOS
    sample = image.resize(sample_size, resample, box=overlap)
    if sample.mode.startswith("I;16"):
        sample = Image.fromarray(((np.asarray(sample, dtype=np.uint32) + 128) // 257).astype(np.uint8))
    rgb = np.zeros((height, width, 3), dtype=np.uint8)
    rgb[py:pb, px:pr] = np.asarray(sample.convert("RGB"))
    mask = np.ones((height, width), dtype=bool)
    mask[py:pb, px:pr] = False
    if footprint is not None:
        mask[py:pb, px:pr] = np.asarray(footprint.resize(sample_size, resample, box=overlap)) < 255
    if sample.has_transparency_data:
        mask[py:pb, px:pr] |= np.asarray(sample.convert("RGBA").getchannel("A")) == 0
    if mask.all():
        raise ValueError("Keep more visible photo pixels near the crop for the fill to use.")
    has_missing = mask.any()

    if model_path and has_missing:
        x, y = (MODEL_SIZE - width) // 2, (MODEL_SIZE - height) // 2
        pads = ((y, MODEL_SIZE - height - y), (x, MODEL_SIZE - width - x))
        fill = predict_fill(np.pad(rgb, (*pads, (0, 0)), mode="reflect"),
                            np.pad(mask, pads, mode="reflect"), model_path)
        pixels = np.asarray(fill.crop((x, y, x + width, y + height)))
    else:
        pixels = cv2.inpaint(rgb, mask.astype(np.uint8), 3, cv2.INPAINT_NS) if has_missing else rgb

    if has_missing:
        distance, labels = cv2.distanceTransformWithLabels(mask.astype(np.uint8), cv2.DIST_L2, 5,
                                                           labelType=cv2.DIST_LABEL_PIXEL)
        known = ~mask
        source_tone = _local_average(rgb, known)
        edge_tone = source_tone - _local_average(pixels, mask)
        tone_shift = np.zeros((labels.max() + 1, 3), dtype=np.float32)
        tone_shift[labels[known]] = edge_tone[known]
        matched = np.clip(pixels + _local_average(tone_shift[labels], mask), 0, 255)

        # Smooth surfaces need a steady base tone even far from the seam.
        variance = _local_average(rgb.astype(np.float32) ** 2, known) - source_tone ** 2
        deviation = np.sqrt(np.maximum(variance.max(axis=2), 0))
        smoothness = np.clip((10 - deviation) / 7, 0, 1)
        edge_profile = np.zeros((tone_shift.shape[0], 4), dtype=np.float32)
        edge_profile[labels[known], :3] = source_tone[known]
        edge_profile[labels[known], 3] = smoothness[known]
        reference = _local_average(edge_profile[labels], mask)
        matched += (reference[..., :3] - _local_average(matched, mask)) * reference[..., 3:]

        edge_colors = np.zeros((labels.max() + 1, 3), dtype=np.uint8)
        edge_colors[labels[known]] = rgb[known]
        weight = np.clip((9 - distance) / 8, 0, 1)[..., None] ** 2
        pixels = np.rint(np.clip(matched * (1 - weight) + edge_colors[labels] * weight, 0, 255)).astype(np.uint8)

    bounds = ((left - x0) * sx, (top - y0) * sy,
              min(width, (right - x0) * sx), min(height, (bottom - y0) * sy))
    size = max(1, round((right - left) * sx)), max(1, round((bottom - top) * sy))
    return Image.fromarray(pixels).resize(size, Image.Resampling.BICUBIC, box=bounds)


def crop_with_extension(image, box, output_size, original_size, rotation, model_path=None, fill=None):
    """Keep the original pixels inside the crop and fill positions outside the image."""
    left, top, right, bottom = box
    width, height = right - left, bottom - top
    overlap = max(left, 0), max(top, 0), min(right, image.width), min(bottom, image.height)
    ox, oy, oright, obottom = overlap
    if ox >= oright or oy >= obottom:
        raise ValueError("Keep part of the original image inside the crop.")
    if box == overlap and rotation % 90 == 0:
        crop = image.crop(box)
        if crop.size != output_size:
            crop = crop.resize(output_size, Image.Resampling.LANCZOS)
        return crop, None

    if Image.MAX_IMAGE_PIXELS and output_size[0] * output_size[1] > 2 * Image.MAX_IMAGE_PIXELS:
        raise ValueError("The extended crop is too large. Reduce the crop or resize it on export.")

    # Resize only the source overlap before placing it on the output canvas.
    x0 = round((ox - left) * output_size[0] / width)
    y0 = round((oy - top) * output_size[1] / height)
    x1 = round((oright - left) * output_size[0] / width)
    y1 = round((obottom - top) * output_size[1] / height)
    if x0 >= x1 or y0 >= y1:
        raise ValueError("Keep more of the original image inside the crop.")
    inside_size = x1 - x0, y1 - y0
    source = image.crop(overlap)
    if source.mode in ("1", "P") or "transparency" in source.info:
        source = source.convert("RGBA" if source.has_transparency_data else "RGB")
    if source.mode not in ("RGB", "RGBA", "L", "LA", "CMYK") and not source.mode.startswith("I;16"):
        raise ValueError("Inpaint Crop needs an RGB, CMYK, or integer grayscale image.")

    resized = source.resize(inside_size, Image.Resampling.LANCZOS)
    known = Image.new("L", output_size)
    footprint = None
    if rotation % 90:
        footprint = Image.new("L", original_size, 255).rotate(-rotation, expand=True)
        inside = footprint.crop(overlap)
        coverage = inside.resize(inside_size, Image.Resampling.NEAREST)
        if inside_size != source.size and inside.getextrema()[0] == 0:
            # Use nearest samples wherever the Lanczos window can cross the rotated edge.
            kernel_width, kernel_height = (2 * math.ceil(3 * max(1, target / original)) + 3
                                           for target, original in zip(inside_size, source.size))
            valid = np.asarray(coverage)
            safe = cv2.erode(valid, np.ones((1, kernel_width), dtype=np.uint8))
            cv2.erode(safe, np.ones((kernel_height, 1), dtype=np.uint8), dst=safe)
            fringe = Image.fromarray(valid - safe)
            if fringe.getbbox():
                nearest = source.resize(inside_size, Image.Resampling.NEAREST)
                if source.mode.startswith("I;16"):
                    pixels = np.array(resized)
                    np.copyto(pixels, np.asarray(nearest), where=np.asarray(fringe, dtype=bool))
                    resized = Image.fromarray(pixels)
                else:
                    resized.paste(nearest, mask=fringe)
        known.paste(coverage, (x0, y0))
    else:
        known.paste(255, (x0, y0, x1, y1))

    crop = Image.new(source.mode, output_size)
    crop.paste(resized, (x0, y0))
    missing = ImageOps.invert(known)
    region = missing.getbbox()
    if region is None:
        return crop, None
    if not known.getbbox():
        raise ValueError("Keep part of the original image inside the crop.")
    if fill is None:
        fill = _generate_extension(image, box, footprint, model_path)
    left, top, right, bottom = region
    scale_x, scale_y = fill.width / crop.width, fill.height / crop.height
    patch = fill.resize((right - left, bottom - top), Image.Resampling.BICUBIC,
                        box=(left * scale_x, top * scale_y,
                             min(fill.width, right * scale_x), min(fill.height, bottom * scale_y)))
    mask = missing.crop(region)
    if crop.mode.startswith("I;16"):
        pixels = np.array(crop.crop(region))
        predicted = np.asarray(patch.convert("L"), dtype=np.uint16) * 257
        np.copyto(pixels, predicted, where=np.asarray(mask, dtype=bool), casting="unsafe")
        crop.paste(Image.fromarray(pixels), (left, top))
    else:
        crop.paste(patch.convert(crop.mode), (left, top), mask)
    return crop, fill

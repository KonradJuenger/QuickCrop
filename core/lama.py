from functools import lru_cache

import cv2
import numpy as np
from PIL import Image

from core.inpaint import GeneratedFill, polygon_vertices


MODEL_SIZE = 512
MODEL_FILENAME = "lama_512_int8.onnx"
SUPPORTED_MODES = {"1", "P", "L", "LA", "RGB", "RGBA"}


@lru_cache(maxsize=1)
def _session(model_path):
    try:
        import onnxruntime
    except ImportError as error:
        raise RuntimeError("Start QuickCrop with uv run --extra lama python main.py to install LaMa support.") from error

    options = onnxruntime.SessionOptions()
    options.intra_op_num_threads = 4
    session = onnxruntime.InferenceSession(str(model_path), options, providers=["CPUExecutionProvider"])
    inputs = session.get_inputs()
    if len(inputs) != 1 or inputs[0].shape[1:] != [4, MODEL_SIZE, MODEL_SIZE] or inputs[0].type != "tensor(float)":
        raise ValueError(f"Choose the supported LaMa model file, {MODEL_FILENAME}.")
    return session


def predict_fill(rgb, mask, model_path):
    model_input = np.empty((1, 4, MODEL_SIZE, MODEL_SIZE), dtype=np.float32)
    model_input[0, :3] = rgb.transpose(2, 0, 1) / 255.0
    model_input[0, :3] *= 1 - mask
    model_input[0, 3] = mask

    session = _session(model_path)
    result = session.run(None, {session.get_inputs()[0].name: model_input})[0]
    if result.shape != (1, 3, MODEL_SIZE, MODEL_SIZE) or not np.isfinite(result).all():
        raise ValueError("LaMa returned an invalid image.")
    return Image.fromarray(np.rint(result[0].transpose(1, 2, 0).clip(0, 1) * 255).astype(np.uint8))


def generate_fill(image, points, model_path):
    """Generate a reusable fill for the selected polygon using its surrounding context."""
    vertices = polygon_vertices(image.size, points)
    x, y, width, height = cv2.boundingRect(vertices)
    longest = max(width, height)
    side = longest + 2 * max(32, round(longest * 0.2))
    left = max(0, min(image.width - side, x + (width - side) // 2))
    top = max(0, min(image.height - side, y + (height - side) // 2))
    right, bottom = min(left + side, image.width), min(top + side, image.height)
    context = image.crop((left, top, right, bottom)).convert("RGB")

    scale = MODEL_SIZE / max(context.size)
    scaled_width = max(1, round(context.width * scale))
    scaled_height = max(1, round(context.height * scale))
    scale_x, scale_y = scaled_width / context.width, scaled_height / context.height
    pad_x = (MODEL_SIZE - scaled_width) // 2
    pad_y = (MODEL_SIZE - scaled_height) // 2

    mask = np.zeros((scaled_height, scaled_width), dtype=np.uint8)
    model_vertices = np.rint((vertices - (left, top)) * (scale_x, scale_y)).astype(np.int32)
    cv2.fillPoly(mask, [model_vertices], 1)
    if mask.all():
        raise ValueError("Leave some of the image outside the selection for LaMa to use as context.")

    pads = ((pad_y, MODEL_SIZE - scaled_height - pad_y), (pad_x, MODEL_SIZE - scaled_width - pad_x))
    rgb = np.asarray(context.resize((scaled_width, scaled_height), Image.Resampling.LANCZOS))
    rgb = np.pad(rgb, (*pads, (0, 0)), mode="edge")
    mask = np.pad(mask, pads, mode="edge")
    fill = predict_fill(rgb, mask, model_path)
    pixels = fill.resize(
        (max(1, round(width * scale_x)), max(1, round(height * scale_y))),
        Image.Resampling.BILINEAR,
        box=(pad_x + (x - left) * scale_x, pad_y + (y - top) * scale_y,
             pad_x + (x + width - left) * scale_x, pad_y + (y + height - top) * scale_y),
    )
    return GeneratedFill(points, pixels)

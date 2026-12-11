from itertools import count
import math
import os
from pathlib import Path
from tempfile import NamedTemporaryFile

from PIL import ExifTags, Image, ImageOps


TIFF_LAYOUT_TAGS = {
    ExifTags.Base.NewSubfileType, ExifTags.Base.SubfileType,
    ExifTags.Base.ImageWidth, ExifTags.Base.ImageLength,
    ExifTags.Base.BitsPerSample, ExifTags.Base.Compression,
    ExifTags.Base.PhotometricInterpretation, ExifTags.Base.FillOrder,
    ExifTags.Base.StripOffsets, ExifTags.Base.SamplesPerPixel,
    ExifTags.Base.RowsPerStrip, ExifTags.Base.StripByteCounts,
    ExifTags.Base.PlanarConfiguration, ExifTags.Base.Predictor, ExifTags.Base.ColorMap,
    ExifTags.Base.TileWidth, ExifTags.Base.TileLength, ExifTags.Base.TileOffsets,
    ExifTags.Base.TileByteCounts, ExifTags.Base.SubIFDs,
    ExifTags.Base.ExtraSamples, ExifTags.Base.SampleFormat,
}


def rotated_image_size(image_size, rotation):
    """Match the pixel bounds of Pillow's centered, expanded rotation."""
    angle = (-rotation) % 360.0
    width, height = image_size
    if angle in (0, 180):
        return width, height
    if angle in (90, 270):
        return height, width

    radians = -math.radians(angle)
    cosine = round(math.cos(radians), 15)
    sine = round(math.sin(radians), 15)
    center_x, center_y = width / 2, height / 2
    offset_x = cosine * -center_x + sine * -center_y + center_x
    offset_y = -sine * -center_x + cosine * -center_y + center_y
    corners = ((0, 0), (width, 0), (width, height), (0, height))
    xs = [cosine * x + sine * y + offset_x for x, y in corners]
    ys = [-sine * x + cosine * y + offset_y for x, y in corners]
    return math.ceil(max(xs)) - math.floor(min(xs)), math.ceil(max(ys)) - math.floor(min(ys))


def export_geometry(image_size, normalized_crop, downsample, target_res, res_mode, *, allow_outside=False):
    """Return the integer crop box and final output dimensions."""
    width, height = image_size
    nx, ny, nw, nh = normalized_crop
    left, top = int(nx * width), int(ny * height)
    right, bottom = int((nx + nw) * width), int((ny + nh) * height)
    if not allow_outside:
        left, top = max(0, left), max(0, top)
        right, bottom = min(width, right), min(height, bottom)
    crop_width, crop_height = right - left, bottom - top

    if crop_width <= 0 or crop_height <= 0:
        raise ValueError("Invalid crop dimensions")

    output_size = (crop_width, crop_height)
    if downsample:
        if res_mode == "Width":
            output_size = (int(target_res), int(target_res * (crop_height / crop_width)))
        else:
            output_size = (int(target_res * (crop_width / crop_height)), int(target_res))
        if min(output_size) <= 0:
            raise ValueError("Invalid output dimensions")

    return (left, top, right, bottom), output_size


def transform_image(image, rotation, flip_h, flip_v):
    if flip_h:
        image = image.transpose(Image.Transpose.FLIP_LEFT_RIGHT)
    if flip_v:
        image = image.transpose(Image.Transpose.FLIP_TOP_BOTTOM)
    if rotation:
        # Qt rotates clockwise and Pillow rotates counterclockwise.
        image = image.rotate(-rotation, expand=True)
    return image


def _save_as_new(image, output_path, image_format, save_kwargs, reserved_names):
    folder, filename = os.path.split(output_path)
    stem, extension = os.path.splitext(filename)
    for suffix in count(1):
        candidate = filename if suffix == 1 else f"{stem}_{suffix}{extension}"
        if suffix > 1 and candidate.casefold() in reserved_names:
            continue

        path = os.path.join(folder, candidate)
        try:
            stream = open(path, "xb")
        except FileExistsError:
            continue
        except PermissionError:
            if os.path.lexists(path):
                continue
            raise

        try:
            with stream:
                image.save(stream, format=image_format, **save_kwargs)
        except Exception:
            Path(path).unlink(missing_ok=True)
            raise
        return


def _save_overwrite(image, output_path, image_format, save_kwargs):
    # Encode next to the destination so replacement happens only after a successful write.
    stream = NamedTemporaryFile(dir=Path(output_path).parent, prefix=".quickcrop-", suffix=".tmp", delete=False)
    try:
        with stream:
            image.save(stream, format=image_format, **save_kwargs)
        os.replace(stream.name, output_path)
    finally:
        Path(stream.name).unlink(missing_ok=True)


def export_image(source_path: str, normalized_crop: tuple | None, output_path: str,
                 downsample: bool = True, target_res: int = 1080, res_mode: str = "Width",
                 rotation: float = 0, flip_h: bool = False, flip_v: bool = False,
                 retouched_path: str | None = None, inpaint_polygons=(),
                 *, aspect_ratio="4:5", save_as_new=False, reserved_names=(), outpaint=False,
                 outpaint_model=None, outpaint_fill=None):
    """Export an upright image, raising the error if it could not be written."""
    with Image.open(source_path) as source:
        exif = source.getexif()
        icc_profile = source.info.get("icc_profile")
        if retouched_path is None:
            image = ImageOps.exif_transpose(source)
        else:
            with Image.open(retouched_path) as retouched:
                image = retouched.copy()
        exif.pop(ExifTags.Base.Orientation, None)
        if source.format == "TIFF":
            for tag in TIFF_LAYOUT_TAGS:
                exif.pop(tag, None)
        exif_bytes = exif.tobytes() if exif else None

    if inpaint_polygons:
        from core.inpaint import apply_inpaint

        for polygon in inpaint_polygons:
            image = apply_inpaint(image, polygon)

    original_size = image.size
    image = transform_image(image, rotation, flip_h, flip_v)
    if normalized_crop is None:
        normalized_crop = calculate_default_crop(*image.size, aspect_ratio)
    box, output_size = export_geometry(image.size, normalized_crop, downsample, target_res, res_mode,
                                       allow_outside=outpaint)
    if outpaint:
        from core.outpaint import crop_with_extension

        output, _ = crop_with_extension(image, box, output_size, original_size, rotation,
                                        outpaint_model, outpaint_fill)
    else:
        output = image.crop(box)
        if downsample:
            output = output.resize(output_size, Image.Resampling.LANCZOS)

    Path(output_path).parent.mkdir(parents=True, exist_ok=True)
    extension = Path(output_path).suffix.lower()
    image_format = Image.registered_extensions().get(extension)
    if image_format is None:
        raise ValueError(f"Unsupported image extension {extension or '(none)'}")
    save_kwargs = {}
    if image_format == "JPEG":
        save_kwargs["quality"] = 100
    if icc_profile:
        save_kwargs["icc_profile"] = icc_profile
    if exif_bytes:
        save_kwargs["exif"] = exif_bytes

    if save_as_new:
        _save_as_new(output, output_path, image_format, save_kwargs, reserved_names)
    else:
        _save_overwrite(output, output_path, image_format, save_kwargs)


def process_image(*args, **kwargs):
    """Return a success flag for callers that do not need export error details."""
    try:
        export_image(*args, **kwargs)
    except Exception as error:
        print(f"Error processing image: {error}")
        return False
    return True


def calculate_default_crop(image_width: int, image_height: int, target_ratio_str: str) -> tuple:
    """
    Calculate default normalized crop rect (x, y, w, h) for a given aspect ratio.
    """
    try:
        ratio_text = str(target_ratio_str).strip().replace(" ", "").replace("/", ":")
        if ":" in ratio_text:
            w_str, h_str = ratio_text.split(":", 1)
            w = int(w_str)
            h = int(h_str)
            if w > 0 and h > 0:
                gcd = math.gcd(w, h)
                w //= gcd
                h //= gcd
                target_aspect = w / h
            else:
                target_aspect = 1.0
        else:
            target_aspect = 1.0
    except (ValueError, ZeroDivisionError):
        target_aspect = 1.0

    img_ratio = image_width / image_height

    draw_w = 1.0
    draw_h = 1.0

    if img_ratio > target_aspect:
        # Image is wider than target: fit height, crop width
        draw_w = target_aspect / img_ratio
    else:
        # Image is taller than target: fit width, crop height
        draw_h = img_ratio / target_aspect

    dx = (1.0 - draw_w) / 2
    dy = (1.0 - draw_h) / 2
    
    return (dx, dy, draw_w, draw_h)

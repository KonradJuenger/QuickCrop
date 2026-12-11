import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import numpy as np
from PIL import Image

from core.lama import MODEL_SIZE
from core.outpaint import crop_with_extension
from core.processor import export_geometry, process_image, transform_image


class OutpaintTests(unittest.TestCase):
    def test_smooth_background_stays_bright_at_the_outer_edge(self):
        background = (242, 240, 235)
        source = Image.new("RGB", (320, 420), background)
        box = (-180, -40, 320, 460)

        def vignette(_rgb, _mask, _model_path):
            side = np.linspace(0, 1, MODEL_SIZE, dtype=np.float32)
            darkness = np.maximum(1 - side * 4, 0) * 22
            pixels = np.broadcast_to(np.array(background) - darkness[None, :, None], (MODEL_SIZE, MODEL_SIZE, 3))
            return Image.fromarray(pixels.round().astype(np.uint8))

        with patch("core.outpaint.predict_fill", side_effect=vignette):
            output, _ = crop_with_extension(source, box, (1000, 1000), source.size, 0, "test.onnx")

        outer = np.asarray(output, dtype=np.int16)[320:680, :32]
        self.assertLess(np.abs(outer - background).mean(), 2.5)
        self.assertEqual(output.getpixel((360, 500)), background)

    def test_fill_uses_off_crop_photo_context_and_matches_the_seam(self):
        background = (187, 198, 215)
        source = Image.new("RGB", (240, 160), background)
        source.paste((50, 85, 110), (0, 0, 240, 40))
        box = (190, 40, 285, 130)

        def predict(rgb, mask, _model_path):
            self.assertTrue(mask.any())
            self.assertIn(50, rgb[~mask, 0])
            return Image.new("RGB", (MODEL_SIZE, MODEL_SIZE), (102, 105, 109))

        with patch("core.outpaint.predict_fill", side_effect=predict):
            output, _ = crop_with_extension(source, box, (95, 90), source.size, 0, "test.onnx")

        self.assertEqual(output.crop((0, 0, 50, 90)).tobytes(), source.crop((190, 40, 240, 130)).tobytes())
        for x in (50, 70, 94):
            self.assertLess(max(abs(a - b) for a, b in zip(output.getpixel((x, 45)), background)), 8)

    def test_export_reuses_fill_and_keeps_source_pixels(self):
        source_color, fill_color = (25, 50, 75), (85, 100, 120)
        fill = Image.new("RGB", (36, 24), fill_color)
        with TemporaryDirectory() as folder:
            path = Path(folder)
            source, output = path / "source.png", path / "extended.png"
            Image.new("RGB", (60, 40), source_color).save(source)
            self.assertTrue(process_image(
                str(source), (-0.25, 0, 1.5, 1), str(output), downsample=False,
                outpaint=True, outpaint_fill=fill,
            ))
            with Image.open(output) as image:
                self.assertEqual(image.size, (90, 40))
                self.assertEqual(image.getpixel((0, 20)), fill_color)
                self.assertEqual(image.getpixel((15, 20)), source_color)
                self.assertEqual(image.getpixel((74, 20)), source_color)
                self.assertEqual(image.getpixel((89, 20)), fill_color)
            self.assertEqual(export_geometry((60, 40), (-0.25, 0, 1.5, 1), False, 0, "Width")[1], (60, 40))

    def test_fills_rotated_corners_without_changing_original_bit_depth(self):
        source = Image.fromarray(np.full((40, 60), 32768, dtype=np.uint16))
        rotated = transform_image(source, 30, False, False)
        box = (0, 0, rotated.width, rotated.height)
        fill = Image.new("RGB", (10, 10), (100, 100, 100))
        output, _ = crop_with_extension(rotated, box, rotated.size, source.size, 30, fill=fill)
        self.assertEqual(output.mode, source.mode)
        self.assertEqual(output.getpixel((0, 0)), 25700)
        self.assertEqual(output.getpixel((rotated.width // 2, rotated.height // 2)), 32768)

    def test_resize_excludes_black_padding_at_rotated_edges(self):
        value = 242
        fill = Image.new("RGB", (26, 26), (value,) * 3)
        for mode, color, tolerance in (("RGB", (value,) * 3, 1), ("I;16", value * 257, 257)):
            with self.subTest(mode=mode):
                source = Image.new(mode, (120, 80), color)
                rotated = transform_image(source, 27, False, False)
                size = tuple(round(dimension * 1.6) for dimension in rotated.size)
                output, _ = crop_with_extension(rotated, (0, 0, *rotated.size), size, source.size, 27, fill=fill)
                difference = np.abs(np.asarray(output, dtype=np.int32) - color)
                self.assertLessEqual(difference.max(), tolerance)

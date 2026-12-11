import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from PIL import Image, ImageDraw

from core.inpaint import GeneratedFill, apply_inpaint
from core.processor import process_image


class InpaintTests(unittest.TestCase):
    def test_generated_fill_replays_on_export_only_inside_polygon(self):
        polygon = ((0.25, 0.25), (0.75, 0.25), (0.25, 0.75))
        fill = GeneratedFill(polygon, Image.new("RGB", (20, 20), (90, 110, 125)))
        original = (24, 39, 61, 190)
        with TemporaryDirectory() as folder:
            source = Path(folder) / "source.png"
            output = Path(folder) / "export.png"
            Image.new("RGBA", (160, 120), original).save(source)

            preview = apply_inpaint(Image.new("RGBA", (80, 60), original), fill)
            self.assertEqual(preview.getpixel((25, 20)), (90, 110, 125, 190))
            self.assertTrue(process_image(
                str(source), (0, 0, 1, 1), str(output), downsample=False, inpaint_polygons=(fill,),
            ))
            with Image.open(output) as exported:
                self.assertEqual(exported.getpixel((50, 40)), preview.getpixel((25, 20)))
                self.assertEqual(exported.getpixel((110, 80)), original)

    def test_preview_and_zoomed_export_preserve_background_tone(self):
        polygon = ((0.12, 0.12), (0.88, 0.12), (0.88, 0.88), (0.12, 0.88))
        for background in ((27, 17, 13), (236, 235, 230)):
            with self.subTest(background=background), TemporaryDirectory() as folder:
                source_path = Path(folder) / "source.png"
                output_path = Path(folder) / "export.png"
                image = Image.new("RGB", (768, 672), background)
                ImageDraw.Draw(image).rectangle((130, 120, 640, 550), fill=(120, 125, 130))
                image.save(source_path)

                preview = image.resize((192, 168), Image.Resampling.BILINEAR)
                preview = apply_inpaint(preview, polygon)
                self.assertEqual(preview.getpixel((96, 84)), background)

                self.assertTrue(process_image(
                    str(source_path), (0.32, 0.24, 0.36, 0.52), str(output_path),
                    downsample=True, target_res=360, inpaint_polygons=(polygon,),
                ))
                with Image.open(output_path) as output:
                    self.assertEqual(output.getpixel((output.width // 2, output.height // 2)), background)

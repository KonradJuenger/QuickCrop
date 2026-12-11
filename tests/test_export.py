import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from PIL import Image

from core.processor import export_image, process_image


class ExportTests(unittest.TestCase):
    def test_failed_overwrite_preserves_the_previous_export(self):
        with TemporaryDirectory() as folder:
            source = Path(folder) / "source.png"
            target = Path(folder) / "photo.png"
            Image.new("RGB", (20, 20)).save(source)
            target.write_bytes(b"previous export")

            def fail_after_writing(stream, **_kwargs):
                stream.write(b"partial image")
                raise OSError("disk is full")

            with patch.object(Image.Image, "save", side_effect=fail_after_writing):
                with self.assertRaisesRegex(OSError, "disk is full"):
                    export_image(source, (0, 0, 1, 1), target, downsample=False)

            self.assertEqual(target.read_bytes(), b"previous export")
            self.assertCountEqual(target.parent.iterdir(), [source, target])

    def test_export_as_new_preserves_existing_files_and_other_batch_names(self):
        with TemporaryDirectory() as folder:
            source = Path(folder) / "source.png"
            target = Path(folder) / "photo.png"
            Image.new("RGB", (20, 20), (100, 110, 120)).save(source)
            target.write_bytes(b"existing file")
            target.with_name("photo_3.png").mkdir()

            def export():
                return process_image(
                    str(source), (0, 0, 1, 1), str(target), downsample=False,
                    save_as_new=True, reserved_names={"photo_2.png"},
                )

            with ThreadPoolExecutor(max_workers=2) as pool:
                self.assertEqual(list(pool.map(lambda _: export(), range(2))), [True, True])

            self.assertEqual(target.read_bytes(), b"existing file")
            self.assertFalse(target.with_name("photo_2.png").exists())
            for name in ("photo_4.png", "photo_5.png"):
                with Image.open(target.with_name(name)) as output:
                    self.assertEqual(output.getpixel((0, 0)), (100, 110, 120))

            self.assertTrue(process_image(str(source), (0, 0, 1, 1), str(target), downsample=False))
            with Image.open(target) as output:
                self.assertEqual(output.getpixel((0, 0)), (100, 110, 120))

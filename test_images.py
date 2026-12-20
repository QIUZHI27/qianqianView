"""Exercise the viewer's actual codecs with small, temporary fixtures."""
from __future__ import annotations

from contextlib import closing
from io import BytesIO
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PIL import Image, UnidentifiedImageError
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication

import images


def _sample():
    photo = Image.new("RGBA", (64, 64), (250, 30, 20, 255))
    photo.paste((34, 173, 123, 0), (0, 0, 32, 32))
    photo.paste((50, 50, 100, 128), (0, 32, 32, 64))
    return photo


class ImageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name) / "带 空格的目录 #2"
        self.folder.mkdir()

    def test_writer_round_trip_and_transparency(self):
        # Check every format advertised by the Save As dialog, including aliases.
        expected = {"png": "PNG", "jpg": "JPEG", "jpeg": "JPEG", "webp": "WEBP",
                    "bmp": "BMP", "gif": "GIF", "tif": "TIFF", "tiff": "TIFF",
                    "avif": "AVIF", "ico": "ICO", "heic": "HEIF", "jp2": "JPEG2000"}
        self.assertEqual(images.WRITERS, expected)
        src = _sample()
        pixels = src.tobytes()
        for ext, kind in expected.items():
            with self.subTest(ext=ext):
                path = self.folder / f"图层_副本 🟢.{ext.upper()}"
                data = images.encode(src, ext, quality=94)
                images.write_checked(path, data)
                self.assertEqual(path.read_bytes(), data)
                with closing(images.Photo(path)) as photo:
                    self.assertEqual((photo.kind, photo.frames, photo.animated), (kind, 1, False))
                    self.assertEqual(photo.image.size, src.size)
                    self.assertEqual(photo.image.mode, "RGBA")
                    red = photo.image.getpixel((48, 16))
                    for actual, target in zip(red, (250, 30, 20, 255)):
                        self.assertAlmostEqual(actual, target, delta=8)
                    clear = photo.image.getpixel((16, 16))
                    mid = photo.image.getpixel((16, 48))
                    if kind in ("JPEG", "BMP"):
                        self.assertTrue(all(c > 249 for c in clear))
                        for actual, target in zip(mid, (152, 152, 177, 255)):
                            self.assertAlmostEqual(actual, target, delta=6)
                    else:
                        self.assertEqual(clear[3], 0)
                        if kind not in ("GIF",):
                            self.assertAlmostEqual(mid[3], 128, delta=3)
                    if kind in ("PNG", "TIFF", "JPEG2000", "ICO"):
                        self.assertEqual(photo.image.tobytes(), pixels)
                self.assertFalse(images.thumbnail(path).isNull())
                self.assertEqual(src.tobytes(), pixels)

    def test_png_lossless_alpha_and_palette_transparency(self):
        opaque = Image.new("RGBA", (101, 53), "#8ab6e2")
        partial = opaque.copy()
        partial.putpixel((100, 52), (1, 2, 3, 254))
        palette = Image.new("P", (11, 9), color=0)
        palette.putpalette([255, 0, 0, 0, 0, 255])
        palette.putpixel((9, 8), 1)
        palette.info["transparency"] = bytes([0, 128])
        for image, mode in [(opaque, "RGB"), (partial, "RGBA"), (palette, "RGBA")]:
            with self.subTest(mode=image.mode):
                pixels = image.convert("RGBA").tobytes()
                data = images.encode(image, "png")
                with Image.open(BytesIO(data)) as got:
                    self.assertEqual(got.mode, mode)
                    self.assertEqual(got.convert("RGBA").tobytes(), pixels)
                self.assertEqual(image.convert("RGBA").tobytes(), pixels)

    def test_balanced_filter_checks_both_axes(self):
        source = (800, 480)
        self.assertEqual(images.resize_filter(source, (200, 120)), Image.Resampling.BILINEAR)
        for target in [(201, 120), (200, 121), (600, 360), (801, 481)]:
            self.assertEqual(images.resize_filter(source, target), Image.Resampling.LANCZOS)

    def test_qt_channel_order_and_ownership(self):
        src = _sample()
        qi = images.qimage(src)
        original = src.tobytes()
        src.paste((0, 0, 0, 0), (0, 0, 64, 64))
        restored = images.pillow(qi)
        qi.fill(0)
        self.assertEqual(restored.tobytes(), original)
        gray = Image.new("L", (3, 2), 73)
        self.assertEqual(images.pillow(images.qimage(gray)).getpixel((1, 1)), (73, 73, 73, 255))
        with self.assertRaises(ValueError):
            images.pillow(QImage())

    def _multi(self, suffix, durations=(40, 140, 250)):
        frames = [Image.new("RGB", (64, 64), color) for color in ("red", "lime", "blue")]
        path = self.folder / ("逐帧." + suffix)
        opts = {"duration": list(durations), "loop": 0} if suffix not in ("heif", "tif") else {}
        frames[0].save(path, save_all=True, append_images=frames[1:], **opts)
        return path

    def test_animated_frame_pixels_timing_and_rewind(self):
        for ext, kind in (("gif", "GIF"), ("png", "PNG"), ("webp", "WEBP"), ("avif", "AVIF")):
            with self.subTest(kind=kind):
                with closing(images.Photo(self._multi(ext))) as photo:
                    self.assertEqual((photo.frames, photo.animated, photo.kind), (3, True, kind))
                    delays = [photo.delay]
                    for index in (1, 2, 0):
                        frame = photo.frame(index)
                        self.assertEqual(photo.index, index)
                        self.assertGreater(frame.getpixel((32, 32))[index], 240)
                        delays.append(photo.delay)
                    self.assertEqual(delays, [40, 140, 250, 40])

    def test_gif_minimum_delay_and_seek_failure(self):
        with closing(images.Photo(self._multi("gif", (10, 200, 20)))) as photo:
            self.assertEqual(photo.delay, 20)
            photo.frame(1)
            with self.assertRaises(EOFError):
                photo.frame(3)
            self.assertEqual(photo.index, 1)
            self.assertEqual(photo.image.getpixel((13, 25)), (0, 255, 0, 255))
            self.assertEqual(photo.frame(0).getpixel((13, 25)), (255, 0, 0, 255))

    def test_heif_and_tiff_are_multipage_not_animations(self):
        for ext, kind in (("heif", "HEIF"), ("tif", "TIFF")):
            with self.subTest(kind=kind):
                with closing(images.Photo(self._multi(ext))) as photo:
                    self.assertEqual((photo.frames, photo.animated, photo.kind), (3, False, kind))
                    for index in (0, 2, 1):
                        self.assertGreater(photo.frame(index).getpixel((20, 20))[index], 240)

    def test_exif_auto_orientation_thumbnail_and_clean_exports(self):
        image = Image.new("RGB", (300, 160), "navy")
        image.paste("red", (0, 0, 120, 160))
        exif = Image.Exif()
        exif[274] = 6
        exif[271] = "ViewerTests"
        exif[34853] = {1: "N", 2: (10, 20, 30)}
        path = self.folder / "竖向.jpg"
        image.save(path, exif=exif)
        before = path.read_bytes()
        with closing(images.Photo(path, auto_rotate=False)) as source:
            self.assertEqual(source.image.size, (300, 160))
            self.assertEqual(source.exif["Orientation"], "6")
            self.assertEqual(source.exif["Make"], "ViewerTests")
            self.assertIn("GPSInfo", source.exif)
            for ext in ("png", "heic", "avif", "jpg", "webp", "tiff"):
                with self.subTest(ext=ext):
                    with Image.open(BytesIO(images.encode(source.image, ext))) as copy:
                        self.assertFalse({271, 274, 34853}.intersection(copy.getexif()))
        with closing(images.Photo(path)) as photo:
            self.assertEqual(photo.image.size, (160, 300))
            self.assertGreater(photo.image.getpixel((50, 25))[0], 225)
            self.assertGreater(photo.image.getpixel((50, 240))[2], 90)
        thumb = images.thumbnail(path)
        self.assertFalse(thumb.isNull())
        self.assertLess(thumb.width(), thumb.height())
        self.assertLessEqual(thumb.height(), 126)
        self.assertGreater(thumb.pixelColor(12, 12).red(), 220)
        self.assertEqual(path.read_bytes(), before)

    def test_svg_alpha_and_size(self):
        path = self.folder / "图形.SVG"
        path.write_text('<svg xmlns="http://www.w3.org/2000/svg" width="320" height="180">'
                        '<rect x="40" y="40" width="100" height="90" fill="#00ff99"/></svg>', encoding="utf-8")
        with closing(images.Photo(path)) as photo:
            self.assertEqual(photo.kind, "SVG")
            self.assertEqual(photo.image.size, (320, 180))
            self.assertEqual(photo.image.getpixel((60, 60)), (0, 255, 153, 255))
            self.assertEqual(photo.image.getpixel((10, 10))[3], 0)
        thumb = images.thumbnail(path)
        self.assertEqual((thumb.width(), thumb.height()), (160, 90))

    def test_thin_svg_retains_one_pixel(self):
        path = self.folder / "长图.svg"
        path.write_text('<svg xmlns="http://www.w3.org/2000/svg" width="100000" height="1">'
                        '<rect width="100000" height="1" fill="red"/></svg>', encoding="utf-8")
        with images.open_image(path) as image:
            self.assertEqual(image.size, (8192, 1))
        thumb = images.thumbnail(path)
        self.assertEqual((thumb.width(), thumb.height()), (160, 1))

    def test_corrupt_and_missing_inputs(self):
        for name in ("坏图.png", "broken.avif", "broken.heif", "empty.svg"):
            with self.subTest(name=name):
                path = self.folder / name
                path.write_bytes(b"not an image!" if name != "empty.svg" else b"")
                with self.assertRaises((UnidentifiedImageError, ValueError, OSError)):
                    images.Photo(path)
                self.assertTrue(images.thumbnail(path).isNull())
                path.unlink()
        path = self.folder / "missing.jpg"
        self.assertTrue(images.thumbnail(path).isNull())
        with self.assertRaises(FileNotFoundError):
            images.Photo(path)
        with self.assertRaises(ValueError):
            images.encode(_sample(), "bad")

    def test_initial_decode_failure_closes_reader(self):
        with patch.object(images, "open_image") as open_image:
            reader = open_image.return_value
            reader.n_frames = 1
            reader.info = {}
            reader.convert.side_effect = OSError("decode error")
            fixture = self.folder / "模拟.png"
            fixture.write_bytes(b"simulated image data")
            with self.assertRaisesRegex(OSError, "decode error"):
                images.Photo(fixture, auto_rotate=False)
            reader.close.assert_called_once()

    def test_checked_new_file_no_overwrite_and_replacement(self):
        old = images.encode(_sample(), "png")
        replacement = images.encode(Image.new("RGB", (16, 24), "blue"), "png")
        path = self.folder / "a.b.png"
        self.assertEqual(images.unique(path), str(path))
        images.write_checked(path, old)
        self.assertEqual(path.read_bytes(), old)
        with self.assertRaises(FileExistsError):
            images.write_checked(path, replacement)
        self.assertEqual(path.read_bytes(), old)
        copy = self.folder / "a.b_1.png"
        self.assertEqual(images.unique(path), str(copy))
        images.write_checked(copy, old)
        self.assertEqual(images.unique(path), str(self.folder / "a.b_2.png"))
        images.write_checked(path, replacement, replace=True)
        self.assertEqual(path.read_bytes(), replacement)
        self.assertEqual(copy.read_bytes(), old)
        self.assertEqual(set(self.folder.iterdir()), {path, copy})

    def test_corrupt_output_cannot_replace_existing_file(self):
        path = self.folder / "原文件.png"
        data = images.encode(_sample(), "png")
        path.write_bytes(data)
        for payload in (b"", b"bad", data[:len(data) // 2]):
            with self.subTest(size=len(payload)):
                with self.assertRaises((OSError, ValueError)):
                    images.write_checked(path, payload, replace=True)
                self.assertEqual(path.read_bytes(), data)
                self.assertEqual(list(self.folder.iterdir()), [path])
        with patch.object(images.os, "replace", side_effect=PermissionError("locked")):
            with self.assertRaises(PermissionError):
                images.write_checked(path, images.encode(_sample(), "jpg"), replace=True)
        self.assertEqual(path.read_bytes(), data)
        self.assertEqual(list(self.folder.iterdir()), [path])

    def test_folder_filter_sort_and_reverse(self):
        for i, name in enumerate(("图10.JPG", "图2.png", "图3.webp", "忽略.txt")):
            path = self.folder / name
            path.write_bytes(b"0" * (20 - i))
            os.utime(path, (1_650_000_000 + i, 1_650_000_000 + i))
        (self.folder / "目录.png").mkdir()

        def order(key, reverse=False):
            return [Path(p).name for p in images.folder_files(self.folder, key, reverse)]

        self.assertEqual(order(0), ["图2.png", "图3.webp", "图10.JPG"])
        self.assertEqual(order(0, True), ["图10.JPG", "图3.webp", "图2.png"])
        self.assertEqual(order(1), ["图10.JPG", "图2.png", "图3.webp"])
        self.assertEqual(order(2), ["图3.webp", "图2.png", "图10.JPG"])
        self.assertEqual(order(3), ["图10.JPG", "图2.png", "图3.webp"])

    def test_sort_long_numeric_names(self):
        first, last = "x2.png", "x" + "3" * 201 + ".png"
        self.assertEqual(sorted([last, first], key=images.natural), [first, last])


if __name__ == "__main__":
    unittest.main()

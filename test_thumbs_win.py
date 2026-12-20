"""Exercise direct COM activation and registration policy without writing the registry."""

import io
import shutil
import struct
import sys
import tempfile
import unittest
from pathlib import Path

from PIL import Image, TiffImagePlugin

import thumbs_win as tw


class MemoryRegistry:
    def __init__(self):
        self.data = {}
        self.machine = {}
        self.keys = set()
        self.fail = None

    def read(self, row, merged=False):
        return self.data.get(row, self.machine.get(row) if merged else None)

    def exists(self, key, merged=False):
        return key in self.keys or (merged and any(k == key for k, n in self.machine))

    def write(self, row, expected, new):
        if self.fail == row or self.read(row) != expected:
            raise OSError("write refused")
        if new is None:
            del self.data[row]
        else:
            self.data[row] = new
            key = row[0]
            while key in tw._allowed_keys():
                self.keys.add(key)
                if "\\" not in key:
                    break
                key = key.rsplit("\\", 1)[0]

    def remove_empty(self, key):
        if any(k == key for k, n in self.data) or any(
            k.startswith(key + "\\") for k in self.keys
        ):
            return
        self.keys.discard(key)


class RegistrationTests(unittest.TestCase):
    def setUp(self):
        self.r = MemoryRegistry()

    def test_enable_repair_remove(self):
        self.r.keys.add(".psd")
        result = tw.configure(self.r, tw.DLL, ["psd", "psb", "cr3"])
        self.assertEqual(result.affected, ["cr3", "psb", "psd"])
        self.assertEqual(self.r.read((tw.SERVER, "")), str(tw.DLL))
        self.assertEqual(self.r.read((tw.CLASS, "")), "千千看图缩略图（64 位）")
        self.assertEqual(tw.DLL.name, "千千看图缩略图.dll")
        self.assertEqual(tw.CLIENT.name, "千千看图缩略图检测.exe")
        self.assertEqual(self.r.read((tw.SERVER, "ThreadingModel")), "Apartment")
        self.assertEqual(self.r.read(tw.handler("cr3")), tw.CLSID)
        self.assertEqual(tw.configure(self.r, tw.DLL, ["psd"]).writes, 0)
        del self.r.data[tw.handler("psd")]
        self.assertEqual(tw.configure(self.r, tw.DLL, ["psd"]).affected, ["psd"])
        tw.configure(self.r, tw.DLL, remove=True)
        self.assertEqual(self.r.data, {})
        self.assertEqual(self.r.keys, {".psd"})
        self.assertEqual(tw.configure(self.r, tw.DLL, remove=True).writes, 0)

    def test_other_provider_and_moved_package(self):
        self.r.write(tw.handler("pdf"), None, "{other}")
        self.r.machine[tw.handler("webp")] = "{system}"
        result = tw.configure(self.r, tw.DLL, ["pdf", "webp", "psd", "ai"])
        self.assertEqual(result.skipped, ["pdf", "webp"])
        foreign = (tw.handler("ai")[0], "third-party")
        self.r.write(foreign, None, "already here")
        self.r.write(tw.handler("psd"), tw.CLSID, "{new}")
        snapshot = self.r.data.copy()
        with self.assertRaises(ValueError):
            tw.configure(self.r, tw.DLL.parent / "another" / tw.DLL.name, remove=True)
        self.assertEqual(self.r.data, snapshot)
        tw.configure(self.r, tw.DLL, remove=True)
        self.assertEqual(
            self.r.data,
            {
                tw.handler("psd"): "{new}",
                tw.handler("pdf"): "{other}",
                foreign: "already here",
            },
        )
        self.assertEqual(self.r.machine, {tw.handler("webp"): "{system}"})

    def test_new_class_does_not_reassign_previous_handler(self):
        previous = "{4C5AACD3-0FF4-4D6D-8296-C12FE0C90296}"
        self.assertNotEqual(tw.CLSID, "{F971A0C2-1CB2-4563-BBE7-CD9F04475C87}")
        self.assertNotEqual(tw.CLSID, previous)
        self.r.keys.add("CLSID\\" + previous)
        self.r.write(tw.handler("psd"), None, previous)
        original = self.r.data.copy()
        result = tw.configure(self.r, tw.DLL, ["psd", "psb"])
        self.assertEqual(result.skipped, ["psd"])
        self.assertEqual(self.r.read(tw.handler("psb")), tw.CLSID)
        self.assertEqual(self.r.read(tw.handler("psd")), previous)
        tw.configure(self.r, tw.DLL, remove=True)
        self.assertEqual(self.r.data, original)
        self.assertIn("CLSID\\" + previous, self.r.keys)

    def test_rollback_and_invalid_scope(self):
        for selection in [[], ["bat"], ["..\\unrelated"]]:
            with self.assertRaises(ValueError):
                tw.configure(self.r, tw.DLL, selection)
        self.r.fail = tw.handler("psd")
        with self.assertRaises(OSError):
            tw.configure(self.r, tw.DLL, ["psb", "psd"])
        self.assertFalse(self.r.data or self.r.keys)
        self.r.fail = None
        tw.configure(self.r, tw.DLL, ["psb", "psd"])
        before = self.r.data.copy()
        self.r.fail = (tw.SERVER, "")
        with self.assertRaises(OSError):
            tw.configure(self.r, tw.DLL, remove=True)
        self.assertEqual(self.r.data, before)


def psd(psb=False, packed=False, resources=b""):
    header = struct.pack(
        ">4sH6xHIIHHII", b"8BPS", 2 if psb else 1, 3, 8, 16, 8, 3, 0, len(resources)
    )
    layers = bytes(8 if psb else 4)
    values = [255] * 4 + [0] * 4 + [0] * 8 + [0] * 4 + [255] * 4
    if packed:
        rows = b"".join(bytes([241, x]) for x in values)
        table = (b"\0\0\0\2" if psb else b"\0\2") * 24
        return header + resources + layers + b"\0\1" + table + rows
    return (
        header
        + resources
        + layers
        + bytes(2)
        + b"".join(bytes([x]) * 16 for x in values)
    )


@unittest.skipUnless(
    sys.platform == "win32" and struct.calcsize("P") == 8, "Windows x64 only"
)
class DirectComTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.root = root = Path(tmp.name)
        cls.client = root / "thumbs" / tw.CLIENT.name
        site = Path(sys.prefix) / "Lib/site-packages"
        for base, folder, files in [
            (tw.ROOT, "thumbs", [tw.CLIENT.name, tw.DLL.name]),
            (site, "rawpy", ["raw_r.dll", "vcomp140.dll"]),
            (site, "pypdfium2_raw", ["pdfium.dll"]),
        ]:
            (root / folder).mkdir()
            for name in files:
                shutil.copyfile(base / folder / name, root / folder / name)

    def test_flat_and_rle_psd_psb(self):
        for big in (False, True):
            for rle in (False, True):
                path = self.root / ("图层.psb" if big else "图层.psd")
                path.write_bytes(psd(big, rle))
                w, h, pixels = tw.preview(path, 8, self.client)
                self.assertEqual((w, h), (8, 4))
                self.assertEqual(pixels[:4], b"\0\0\xff\xff")
                self.assertEqual(pixels[-4:], b"\xff\0\0\xff")

    def test_embedded_jpeg(self):
        stream = io.BytesIO()
        Image.new("RGB", (24, 12), "green").save(stream, format="JPEG")
        data = stream.getvalue()
        thumb = struct.pack(">6IHH", 1, 24, 12, 72, 864, len(data), 24, 1) + data
        block = (
            struct.pack(">4sH2xI", b"8BIM", 1036, len(thumb))
            + thumb
            + bytes(len(thumb) % 2)
        )
        f = self.root / "嵌入.psd"
        f.write_bytes(psd(resources=block))
        w, h, pixels = tw.preview(f, 64, self.client)
        self.assertEqual((w, h), (24, 12))
        self.assertGreater(pixels[1], 100)

    def test_wic_and_pdfium(self):
        for ext, fmt in (
            ("pdf", "PDF"),
            ("ai", "PDF"),
            ("tbi", "JPEG"),
            ("tif", "TIFF"),
            ("webp", "WEBP"),
        ):
            with self.subTest(ext=ext):
                f = self.root / ("样本." + ext)
                Image.new("RGB", (64, 32), "red").save(f, format=fmt)
                w, h, pixels = tw.preview(f, 32, self.client)
                self.assertEqual((w, h), (32, 16))
                self.assertGreater(pixels[2], 230)
                self.assertLess(pixels[0], 20)
                self.assertEqual(pixels[3], 255)

    def test_invalid_inputs(self):
        path = self.root / "bad.psd"
        for data in (
            b"",
            b"8BPS" + bytes(112),
            psd(packed=True)[:-36],
            b"%PDF-1.0\nbroken",
        ):
            path.write_bytes(data)
            with self.assertRaisesRegex(ValueError, "测试代码 9$"):
                tw.preview(path, 32, self.client)
        with self.assertRaises(ValueError):
            tw.preview(path, 0, self.client)

    def test_dng_without_preview(self):
        f = self.root / "无预览.dng"
        tags = TiffImagePlugin.ImageFileDirectory_v2()
        for key, kind, val in (
            (271, 2, "Test Camera"),
            (272, 2, "Test 1"),
            (262, 3, 32803),
            (33421, 3, (2, 2)),
            (33422, 1, bytes([0, 1, 1, 2])),
            (50706, 1, bytes([1, 4, 0, 0])),
            (50707, 1, bytes([1, 1, 0, 0])),
            (50708, 2, "Test Camera Test 1"),
            (50717, 4, 65535),
            (50778, 3, 21),
        ):
            tags.tagtype[key] = kind
            tags[key] = val
        Image.new("I;16", (128, 64), 5000).save(f, format="TIFF", tiffinfo=tags)
        with self.assertRaisesRegex(ValueError, "测试代码 9$"):
            tw.preview(f, 32, self.client)

    def test_optional_camera_fixtures(self):
        source = tw.ROOT.parent / "out/LumaView-REA-1.1"
        files = [
            source / "RAW_CANON_40D_SRAW_V103.CR2",
            source / "RAW_SIGMA_SD9_SRGB.X3F",
        ]
        if not all(p.is_file() for p in files):
            self.skipTest(
                "optional camera fixtures unavailable outside analysis workspace"
            )
        for path in files:
            w, h, pixels = tw.preview(path, 96, self.client)
            self.assertEqual((w, h), (96, 64))
            self.assertGreater(len(set(pixels[::4])), 20)


if __name__ == "__main__":
    unittest.main()

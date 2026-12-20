"""1.1 integration checks, with the registry, clipboard, and external apps isolated."""

import io
import json
import hashlib
import struct
from tempfile import TemporaryDirectory
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch
from zipfile import ZipFile
from contextlib import closing

import numpy as np
import imagecodecs
from PIL import Image, ImageCms
from PySide6.QtCore import Qt, QEvent, QSettings, QProcess, QStandardPaths
from PySide6.QtWidgets import QApplication, QMessageBox

import main
import saver
import formats
import images
import localdata
import widgets


class Features(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = main.create_app()

    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.db = QSettings(str(self.base / "test.ini"), QSettings.IniFormat)
        self.w = main.Viewer(self.db)
        self.w.setAttribute(Qt.WA_DontShowOnScreen, True)
        self.w.show()
        self.files = [self.base / "01.png", self.base / "02.png"]
        for path, key in zip(self.files, ("red", "blue")):
            Image.new("RGB", (42, 22), key).save(path)
        self.w.open_paths([str(self.files[0])])
        self.app.processEvents()

    def tearDown(self):
        self.w.dirty = False
        self.w.close()
        self.w.deleteLater()
        self.app.sendPostedEvents(None, QEvent.DeferredDelete)

    def test_rotation_view_only_and_restore_preferences(self):
        w = self.w
        w.config["view_rotation"] = True
        w.rotate(1)
        self.assertEqual(w.canvas.sceneRect().width(), 22)
        self.assertEqual(w.canvas.sceneRect().height(), 42)
        self.assertFalse(w.dirty)
        self.assertEqual(w.image.size, (42, 22))
        w.turn(1)
        self.assertEqual(w.canvas.item.rotation(), 0)
        dlg = widgets.Preferences(w, w.config, main.DEFAULTS)
        dlg.restore(main.DEFAULTS)
        self.assertEqual(dlg.values(), main.DEFAULTS)

    def test_effects_intermediate_and_end(self):
        w = self.w
        w.played = 0
        for effect in (5, 6):
            w.config["effect"] = effect
            self.assertEqual(w.idx, effect - 5)
            w.slide_step()
            overlay = w.canvas.findChildren(widgets.SlideTransition)[-1]
            overlay.motion.stop()
            overlay.advance(0.5)
            self.assertFalse(overlay.grab().isNull())
            overlay.advance(1.0)
            pixel = overlay.grab().toImage()
            expected = w.image.getpixel((4, 4))
            self.assertEqual(
                pixel.pixelColor(pixel.width() // 2, pixel.height() // 2).getRgb(), expected
            )
            overlay.deleteLater()

    def test_saver_folder_preview_and_command(self):
        self.assertEqual(saver.parse(["/S"]), ("s", 0))
        self.assertEqual(saver.parse(["/P", "389"]), ("p", 389))
        self.assertEqual(saver.parse(["/c:42"]), ("c", 42))
        self.assertEqual(saver.run(self.app, ["/p:0"]), 2)
        self.assertEqual(saver.playlist(""), [])
        show = saver.Show(saver.playlist(str(self.base)), 1, True)
        show.setAttribute(Qt.WA_DontShowOnScreen, True)
        show.resize(200, 200)
        show.advance()
        self.assertEqual(show.label.pixmap().toImage().pixelColor(3, 3).red(), 255)
        show.advance()
        self.assertEqual(show.label.pixmap().toImage().pixelColor(3, 3).blue(), 255)
        show.tick.stop()
        show.deleteLater()

    def test_share_clipboard_and_paint_with_stubs(self):
        with (
            patch.object(QApplication, "clipboard") as cb,
            patch.object(QMessageBox, "information"),
        ):
            self.w.share()
            mime = cb.return_value.setMimeData.call_args[0][0]
            self.assertEqual(Path(mime.urls()[0].toLocalFile()), self.files[0])
            self.w.rotate(1)
            self.w.share()
            cb.return_value.setImage.assert_called_once()
        with (
            patch.object(QStandardPaths, "writableLocation", return_value=str(self.base)),
            patch.object(QProcess, "startDetached", return_value=(True, 100)) as launch,
            patch.object(Path, "is_file", return_value=True),
        ):
            self.w.paint_copy()
            name, args = launch.call_args[0]
            self.assertEqual(Path(name).name, "mspaint.exe")
            with Image.open(args[0]) as saved:
                self.assertEqual(saved.size, (22, 42))
            with Image.open(self.files[0]) as original:
                self.assertEqual(original.size, (42, 22))

    def test_documents_design_and_batch_inherit_the_application_icon(self):
        import batch
        import design
        import invoice
        import pdfdesk

        source = self.base / "样本.pdf"
        with source.open("xb") as stream:
            batch.make_pdf(self.files, stream, lambda: None)
        self.assertEqual(self.app.applicationDisplayName(), "千千看图")
        expected = self.app.windowIcon().pixmap(32, 32).toImage()
        self.assertFalse(expected.isNull())
        self.enterContext(patch.object(pdfdesk, "QSettings",
                          lambda: QSettings(str(self.base / "pdf.ini"), QSettings.IniFormat)))
        host = pdfdesk.PdfTabs(self.w)
        try:
            reader = host.open_path(source)
            with patch.object(QMessageBox, "information") as info:
                reader.reader_help()
                title, body = info.call_args.args[1:3]
                self.assertIn("千千看图", body)
                self.assertNotRegex(title + body, r"映览|qianqian|LumaView")
            for win in (host, reader, host.new_tab(), design.DesignDialog(parent=self.w),
                        batch.BatchDialog(self.files, self.w, mode="convert"),
                        invoice.InvoiceList(self.w, source), invoice.InvoicePrint(self.w, [source])):
                with self.subTest(window=type(win).__name__):
                    self.assertNotRegex(win.windowTitle(), r"映览|qianqian|LumaView")
                    self.assertEqual(win.windowIcon().pixmap(32, 32).toImage(), expected)
        finally:
            host.close()

    def test_open_project_from_viewer_and_undo(self):
        with patch("design.DesignDialog") as ctor:
            mock = ctor.return_value
            mock.exec.return_value = main.QDialog.Accepted
            mock.result_image = Image.new("RGBA", (40, 40), "green")
            for ext in ("千千看图设计", "lumadesign"):
                target = self.base / ("样片." + ext)
                target.touch()
                self.w.open_paths([str(target)])
                self.assertEqual(ctor.call_args.kwargs["project"], str(target))
                self.assertEqual(self.w.image.size, (40, 40))
                self.assertFalse(self.w.path)
                self.assertTrue(self.w.dirty)
                self.w.dirty = False
            self.w.open_paths([str(self.files[0])])
            self.w.design()
            self.w.history(False)
            self.assertEqual(self.w.image.size, (42, 22))
            self.assertFalse(self.w.dirty)

    def test_external_change_survives_handle_reopen(self):
        self.w.rotate(1)
        new = self.base / "new.png"
        Image.new("RGB", (48, 48), "yellow").save(new)
        with patch("batch.BatchDialog") as batch:
            batch.return_value.exec.side_effect = lambda: new.replace(self.files[0])
            batch.return_value.renamed = {}
            self.w.batch("convert")
        with (
            patch.object(main, "message") as warn,
            patch.object(QMessageBox, "question") as confirm,
        ):
            self.w.save_original()
            self.assertIn("变更", str(warn.call_args.args[1]))
            confirm.assert_not_called()
        with Image.open(self.files[0]) as file:
            self.assertEqual(file.size, (48, 48))

    def test_print_settings_grayscale_a5_landscape(self):
        from PySide6.QtGui import QPageLayout
        from PySide6.QtPrintSupport import QPrinter
        from batch import BatchDialog, print_pages
        import pypdfium2 as pdfium

        dlg = BatchDialog([str(self.files[0])], self.w, "print")
        dlg.print_size.setCurrentText("A5")
        dlg.print_direction.setCurrentIndex(1)
        dlg.print_color.setCurrentIndex(1)
        dlg.print_quality.setCurrentIndex(0)
        dlg.print_copies.setValue(2)
        dlg.print_duplex.setCurrentIndex(3)
        out = self.base / "test.pdf"
        printer = QPrinter()
        printer.setOutputFormat(QPrinter.PdfFormat)
        printer.setOutputFileName(str(out))
        dlg._apply_print_options(printer)
        self.assertEqual(printer.resolution(), 150)
        self.assertEqual(printer.pageLayout().orientation(), QPageLayout.Landscape)
        self.assertEqual(printer.copyCount(), 2)
        self.assertTrue(printer.collateCopies())
        print_pages(printer, self.files[:1])
        with pdfium.PdfDocument(out) as pdf:
            page = pdf[0]
            width, height = page.get_size()
            self.assertAlmostEqual(width, 595, delta=2)
            self.assertAlmostEqual(height, 420, delta=2)
            bitmap = page.render(scale=0.25)
            pixel = bitmap.to_pil().convert("RGB").getpixel((70, 50))
            self.assertTrue(pixel[0] == pixel[1] == pixel[2] and 0 < pixel[0] < 255)
            bitmap.close()
            page.close()
        dlg.deleteLater()

    def test_shell_routes(self):
        with patch.object(self.w, "edit") as edit, patch.object(self.w, "batch") as batch:
            self.w.shell_open("edit", str(self.files[1]))
            edit.assert_called_once()
            self.w.shell_open("print", str(self.files[0]))
            batch.assert_called_once_with("print")
        with patch.object(self.w, "pdf") as pdf, patch.object(main, "message") as warn:
            rd = pdf.return_value.tabs.currentWidget.return_value
            rd.can_print = False
            self.w.shell_open("print", "sample.pdf")
            rd.print_doc.assert_not_called()
            warn.assert_called_once()
            rd.can_print = True
            self.w.shell_open("print", "sample.pdf")
            rd.print_doc.assert_called_once()

    def test_export_rejects_unrecoverable_records(self):
        target = self.base / "local.json"
        for bad in [[r"\\server\share\picture.png"], [r"C:\a.png"] * 10001]:
            self.w.favorites = bad
            with self.assertRaises(ValueError):
                localdata.export_data(self.w, target)
            self.assertFalse(target.exists())

    def test_portability_and_invalid_import(self):
        w = self.w
        w.favorite()
        w.tint = "#256433"
        target = self.base / "千千看图资料.json"
        localdata.export_data(w, target)
        opts, favorites, recent, tint = localdata.parse_data(target, main.DEFAULTS)
        self.assertEqual((opts, favorites, recent, tint), (w.config, w.favorites, w.recent, w.tint))
        data = json.loads(target.read_text(encoding="utf8"))
        self.assertEqual(data["format"], "千千看图.1")
        self.assertNotIn("global", data["options"])
        with self.assertRaises(FileExistsError):
            localdata.export_data(w, target)
        for key, val in [("effect", 7), ("global", True), ("wheel", False)]:
            changed = json.loads(json.dumps(data))
            changed["options"][key] = val
            target.write_text(json.dumps(changed))
            with self.assertRaises(ValueError):
                localdata.parse_data(target, main.DEFAULTS)

    def test_old_profile_keeps_dark_theme_and_protects_local_options(self):
        target = self.base / "previous.json"
        legacy = dict(format="LumaView.1", options={"skin": 1, "capture_key": 21},
                      favorites=[str(self.files[0])], recent=[], tint="")
        target.write_text(json.dumps(legacy))
        options, favorites, _, _ = localdata.parse_data(target, main.DEFAULTS)
        self.assertEqual(favorites, legacy["favorites"])
        self.assertFalse(options["classic"])
        self.assertEqual(options["skin"], 1)
        self.assertEqual(options["capture_key"], main.DEFAULTS["capture_key"])
        self.assertEqual(options["multiple"], main.DEFAULTS["multiple"])
        legacy["format"] = "qianqianView.1"
        target.write_text(json.dumps(legacy))
        options, favorites, _, _ = localdata.parse_data(target, main.DEFAULTS)
        self.assertEqual(options["classic"], main.DEFAULTS["classic"])
        self.assertEqual(favorites, legacy["favorites"])
        self.assertEqual(options["capture_key"], main.DEFAULTS["capture_key"])
        legacy["format"] = "unrecognized.1"
        target.write_text(json.dumps(legacy))
        with self.assertRaisesRegex(ValueError, "千千看图") as err:
            localdata.parse_data(target, main.DEFAULTS)
        self.assertNotRegex(str(err.exception), r"映览|qianqian|LumaView")


class FileTests(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)

    def test_extended_decode_and_reject_missing_data(self):
        for ext, key in formats.CODECS.items():
            p = self.base / ("picture." + ext)
            img = np.zeros((18, 16, 3), "f4" if key in ("rgbe", "exr") else "u1")
            img[:, :, 0] = 1 if img.dtype.kind == "f" else 255
            p.write_bytes(getattr(imagecodecs, key + "_encode")(img))
            with closing(images.Photo(p)) as photo:
                self.assertGreater(photo.image.getpixel((0, 0))[0], 230)
                self.assertEqual(photo.image.size, (16, 18))
            p.write_bytes(b"broken")
            self.assertTrue(images.thumbnail(p).isNull())

    def test_wbmp_and_pfm(self):
        p = self.base / "sample.wbmp"
        p.write_bytes(bytes([0, 0, 2, 1, 128]))
        self.assertEqual(list(formats.bitmap(p).get_flattened_data()), [255, 0])
        p.write_bytes(bytes([0, 0, 128]))
        with self.assertRaises(ValueError):
            images.open_image(p)
        p = self.base / "sample.pfm"
        p.write_bytes(b"PF\n1 2\n-1.0\n" + struct.pack("<6f", 1, 0, 0, 0, 0.5, 0))
        self.assertEqual(images.open_image(p).getpixel((0, 0)), (0, 188, 0))
        with self.assertRaises(ValueError):
            formats.check_size(8001, 8000)

    def test_icc_and_alpha(self):
        img = Image.new("RGBA", (1, 2), (32, 146, 69, 11))
        img.info["icc_profile"] = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
        p = self.base / "pic.png"
        img.save(p)
        with closing(images.Photo(p)) as photo:
            self.assertEqual(photo.color_status, "ICC → sRGB")
            self.assertEqual(photo.image.getpixel((0, 0)), (32, 146, 69, 11))
        img.info["icc_profile"] = b"bad data"
        self.assertEqual(formats.managed(img)[1], "ICC 未应用")
        self.assertEqual(formats.managed(img, False)[1], "")

    def bundle(self, extra="", wrong=False):
        raw = io.BytesIO()
        content = {"千千看图/千千看图.exe": b"test", "千千看图/_internal/使用说明.md": b"example"}
        if extra:
            content[extra] = b"x"
        doc = dict(
            product="千千看图",
            version="1.2.1",
            sha256={name: hashlib.sha256(value).hexdigest() for name, value in content.items()},
        )
        with ZipFile(raw, "w") as z:
            for k, data in content.items():
                z.writestr(k, b"x" if wrong else data)
            z.writestr("千千看图/release.json", json.dumps(doc))
        return ZipFile(raw)

    def test_side_by_side_and_no_replacement(self):
        previous = self.base / "千千看图-1.2"
        previous.mkdir()
        with self.bundle() as z:
            p = localdata.install(z, self.base)
            self.assertEqual(p.name, "千千看图-1.2.1")
            self.assertEqual(list(previous.iterdir()), [])
            self.assertEqual((p / "千千看图.exe").read_bytes(), b"test")
            with self.assertRaises(FileExistsError):
                localdata.install(z, self.base)

    def test_previous_product_has_a_migration_hint(self):
        for old in ("LumaView", "qianqianView"):
            raw = io.BytesIO()
            with ZipFile(raw, "w") as z:
                for file in (old + ".exe", "release.json", "_internal/使用说明.md"):
                    z.writestr(old + "/" + file, b"previous")
            with ZipFile(raw) as z, self.assertRaisesRegex(ValueError, "旧版.*千千看图.*JSON") as err:
                localdata.install(z, self.base)
            self.assertNotRegex(str(err.exception), r"映览|qianqian|LumaView")
        self.assertFalse(list(self.base.iterdir()))

    def test_update_reject_invalid_entry_or_crc(self):
        for bad in (
            "LumaView/LumaView.exe",
            "千千看图/../danger",
            "千千看图/NUL",
            "千千看图/a:stream",
            "z",
            "千千看图/a\\b",
        ):
            with self.bundle(bad) as z, self.assertRaises(ValueError):
                localdata.install(z, self.base)
        with self.bundle(wrong=True) as z, self.assertRaises(ValueError):
            localdata.install(z, self.base)
        self.assertFalse(list(self.base.iterdir()))

    def test_update_rejects_missing_or_malformed_manifest(self):
        for missing, data in ((True, {}), (False, []), (False, {"sha256": []})):
            raw = io.BytesIO()
            with ZipFile(raw, "w") as z:
                z.writestr("千千看图/千千看图.exe", b"test")
                z.writestr("千千看图/_internal/使用说明.md", b"example")
                z.writestr("千千看图/" + ("wrong.json" if missing else "release.json"), json.dumps(data))
            with ZipFile(raw) as z, self.assertRaisesRegex(ValueError, "千千看图.*清单"):
                localdata.install(z, self.base)
        self.assertFalse(list(self.base.iterdir()))

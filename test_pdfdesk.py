"""Small, offline PDF and Qt checks. No physical printer or user PDFs involved."""
import os
import json
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from pypdf import PdfReader, PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject as Name
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMessageBox
from PySide6.QtCore import QSettings

import pdfdesk as pdf


def fixture(path, count=5):
    with PdfWriter() as writer:
        font = DictionaryObject({Name("/Type"): Name("/Font"), Name("/Subtype"): Name("/Type1"),
                                 Name("/BaseFont"): Name("/Helvetica")})
        for i in range(count):
            page = writer.add_blank_page(300 + i * 10, 400)
            page[Name("/Resources")] = DictionaryObject({
                Name("/Font"): DictionaryObject({Name("/F1"): font})})
            stream = DecodedStreamObject()
            stream.set_data(f"BT /F1 17 Tf 20 340 Td (Sample {i + 1} text) Tj ET".encode())
            page.replace_contents(stream)
        writer.add_outline_item(title="Introduction", page_number=0)
        writer.write(path)


def mixed_fixture(source, dest):
    """One ruled grid, one mixed text / raster illustration page and one blank."""
    grid = (b"0 0 0 RG 1 w 40 320 m 240 320 l S 40 260 m 240 260 l S 40 200 m 240 200 l S "
            b"40 320 m 40 200 l S 140 320 m 140 200 l S 240 320 m 240 200 l S "
            b"BT /F1 13 Tf 50 290 Td (Price) Tj 108 0 Td (Total) Tj -108 -60 Td (42) Tj 108 0 Td (84) Tj ET")
    raster = (b"BT /F1 17 Tf 20 340 Td (Notes) Tj ET "
              b"q 80 0 0 80 40 150 cm BI /W 1 /H 1 /CS /RGB /BPC 8 ID \xff\x00\x00 EI Q")
    with PdfReader(source) as reader, PdfWriter() as writer:
        for i, code in enumerate((grid, raster)):
            page = writer.add_page(reader.pages[i])
            stream = DecodedStreamObject()
            stream.set_data(code)
            page.replace_contents(stream)
        writer.add_blank_page(320, 400)
        writer.write(dest)


class PdfChecks(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.source = self.folder / "示例 document.pdf"
        fixture(self.source)
        self.original = self.source.read_bytes()
        settings = patch.object(pdf, "QSettings",
                                lambda: QSettings(str(self.folder / "test.ini"), QSettings.Format.IniFormat))
        settings.start()
        self.addCleanup(settings.stop)
        warnings = patch.object(QMessageBox, "warning", side_effect=lambda _, title, text: self.fail(text))
        warnings.start()
        self.addCleanup(warnings.stop)

    def tearDown(self):
        for widget in self.app.topLevelWidgets():
            if isinstance(widget, pdf.PdfWindow):
                widget.close()
        self.app.processEvents()
        self.assertEqual(self.original, self.source.read_bytes())

    def window(self):
        w = pdf.PdfWindow(str(self.source))
        w.show()
        QTest.qWait(280)
        return w

    def test_range_limits_and_reordering(self):
        self.assertEqual(pdf.parse_pages("3-1，5", 5), [2, 1, 0, 4])
        for invalid in ("", "0", "3,3", "1-4,3", "1-50000000", "2--3", "q", "5,"):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                pdf.parse_pages(invalid, 5)

    def test_compose_without_overwrite(self):
        dest = self.folder / "outputs.pdf"
        extra = self.folder / "extra.pdf"
        fixture(extra, 2)
        pdf.compose_pdf(dest, [(self.source, [2, 0]), (extra, None)], 90)
        with PdfReader(dest) as reader:
            self.assertEqual(reader.metadata.creator, "千千看图")
            self.assertEqual([p.rotation for p in reader.pages], [90] * 4)
            self.assertEqual([int(p.mediabox.width) for p in reader.pages], [320, 300, 300, 310])
        with self.assertRaises(FileExistsError):
            pdf.compose_pdf(self.source, [(self.source, [0])])
        with self.assertRaises(ValueError):
            pdf.compose_pdf(self.folder / "none.pdf", [])
        with self.assertRaises(OSError), pdf.new_file(self.folder / "partial") as out:
            out.write(b"partial")
            raise OSError("simulated failure")
        self.assertFalse((self.folder / "partial").exists())

    def test_render_export_and_pdf_printer(self):
        with pdf.closing(pdf.pdfium.PdfDocument(self.source)) as doc:
            image = self.folder / "out.png"
            pdf.export_image(doc, 0, image, 72, 90)
            loaded = pdf.QImage(str(image))
            self.assertEqual((loaded.width(), loaded.height()), (400, 300))
            self.assertAlmostEqual(loaded.dotsPerMeterX() * .0254, 72, places=1)
            self.assertTrue(any(loaded.pixelColor(x, y).lightness() < 150
                                for x in range(332, 362, 2) for y in range(20, 110, 2)))
            with self.assertRaises(FileExistsError):
                pdf.export_image(doc, 0, image, 72)
            with self.assertRaises(ValueError):
                pdf.render_page(doc, 0, 1000)
            printed = self.folder / "printed.pdf"
            printer = pdf.QPrinter()
            printer.setOutputFormat(pdf.QPrinter.OutputFormat.PdfFormat)
            printer.setResolution(72)
            printer.setOutputFileName(str(printed))
            pdf.print_pages(doc, printer, [0, 2], 0)
            with PdfReader(printed) as reader:
                self.assertEqual(reader.metadata.creator, "千千看图")
                self.assertEqual(len(reader.pages), 2)

    def test_search_and_navigation(self):
        w = self.window()
        self.assertEqual(w.outline.item(0).text(), "Introduction")
        self.assertIn(0, w.visible)
        self.assertIn(0, w.thumb_pages)
        self.assertIn("Sample 1", w._page_text(0))
        w.search.setText("sample")
        for direction, expected in [(1, 0), (1, 1), (-1, 0), (-1, 4), (1, 0)]:
            w.find(direction)
            self.assertEqual(w.current, expected)
            self.assertEqual(w.found, (expected, 0, 6))
            self.assertTrue(w.markers)
        w.search.setText("other")
        w.find()
        self.assertIsNone(w.found)
        self.assertFalse(w.markers)
        w.mode.setCurrentIndex(2)
        w.go(2)
        self.assertEqual(list(w.rects), [2, 3])
        w.step(1)
        self.assertEqual(list(w.rects), [4])
        w.step(-1)
        self.assertEqual(w.current, 2)
        w.rotate(90)
        self.assertEqual(w.rects[2].width(), 400)
        w.mode.setCurrentIndex(3)
        QTest.qWait(200)
        self.assertEqual(len(w.rects), 5)
        self.assertEqual(w.current, 2)
        w.mode.setCurrentIndex(0)
        w._set_zoom(w.level.findText("100%"))
        w.zoom(1.25)
        self.assertAlmostEqual(w.scale, 1.25)
        w.set_tone("夜间")
        QTest.qWait(60)
        self.assertIn(2, w.visible)
        # The reference reader dims the entire canvas without changing the PDF.
        surface = w.view.viewport().grab().toImage()
        self.assertAlmostEqual(surface.pixelColor(surface.rect().center()).lightness(), 150, delta=2)
        self.assertEqual(w.visible[2][0].pixmap().toImage().pixelColor(0, 0).lightness(), 255)

    def test_local_word_export(self):
        source = self.folder / "mixed.pdf"
        dest = self.folder / "mixed.docx"
        with PdfReader(self.source) as reader, PdfWriter() as writer:
            writer.add_page(reader.pages[0])
            writer.add_blank_page(300, 400)
            writer.add_page(reader.pages[2])
            writer.write(source)
        with pdf.closing(pdf.pdfium.PdfDocument(source)) as doc:
            self.assertEqual(pdf.export_docx(doc, [2, 1, 0], dest), 1)
            with self.assertRaises(FileExistsError):
                pdf.export_docx(doc, [0], dest)
            with self.assertRaises(ValueError):
                pdf.export_docx(doc, [], self.folder / "empty.docx")
            self.assertFalse((self.folder / "empty.docx").exists())
            with patch.object(pdf, "page_text", return_value="中文 <test>&\x00\nA\tB"):
                escaped = self.folder / "escaped.docx"
                self.assertEqual(pdf.export_docx(doc, [0], escaped), 0)
                with ZipFile(escaped) as package:
                    root = ET.fromstring(package.read("word/document.xml"))
                    self.assertEqual([t.text for t in root.findall(".//{*}t")], ["中文 <test>&", "A", "B"])
                    self.assertEqual(len(root.findall(".//{*}tab")), 1)
        with ZipFile(dest) as package:
            self.assertIsNone(package.testzip())
            props = ET.fromstring(package.read("docProps/app.xml"))
            self.assertEqual(props.findtext("{*}Application"), "千千看图")
            links = ET.fromstring(package.read("_rels/.rels"))
            self.assertIn("docProps/app.xml", [rel.attrib["Target"] for rel in links])
            for name in package.namelist():
                if name.endswith((".xml", ".rels")):
                    ET.fromstring(package.read(name))
            doc = ET.fromstring(package.read("word/document.xml"))
            self.assertEqual([t.text for t in doc.findall(".//{*}t")], ["Sample 3 text", "Sample 1 text"])
            self.assertEqual(len(doc.findall(".//{*}pageBreakBefore")), 2)
            rel = ET.fromstring(package.read("word/_rels/document.xml.rels"))[0]
            self.assertEqual(rel.attrib["Id"], next(iter(doc.find(".//{*}blip").attrib.values())))
            img = pdf.QImage.fromData(package.read("word/" + rel.attrib["Target"]))
            self.assertEqual((img.width(), img.height()), (600, 800))

    def test_notes_and_bookmarks(self):
        w = self.window()
        w.go(1)
        w.toggle_mark()
        w.marks.setCurrentRow(0)
        with patch.object(pdf.QInputDialog, "getText", return_value=("第二章", True)):
            w._edit_item(w.marks)
        self.assertEqual(w.bookmarks, {1: "第二章"})
        area = w.rects[1].adjusted(10, 30, -150, -315)
        for kind in ["高亮", "下划线", "笔记"]:
            with patch.object(pdf.QInputDialog, "getMultiLineText", return_value=("注释", True)):
                w._add_note(area, kind)
        self.assertEqual(len(w.note_items), 3)
        w.rotate(90)
        self.assertEqual(len(w.note_items), 3)
        dest = self.folder / "annotated.pdf"
        pdf.save_annotated(self.source, dest, w.notes, w.bookmarks, w.rotation)
        with PdfReader(dest) as reader:
            self.assertEqual(reader.outline[-1].title, "第二章")
            annotations = [r.get_object() for r in reader.pages[1].annotations]
            self.assertEqual([o["/Subtype"] for o in annotations], ["/Highlight", "/Underline", "/Text"])
            self.assertEqual(annotations[-1]["/Contents"], "注释")
            self.assertEqual(reader.pages[1].rotation, 90)
        w.close()
        self.app.processEvents()
        w = self.window()
        self.assertEqual(w.bookmarks, {1: "第二章"})
        self.assertEqual(len(w.notes), 3)
        w.annotations.setCurrentRow(1)
        w._edit_item(w.annotations, True)
        self.assertEqual(len(w.notes), 2)
        w.marks.setCurrentRow(0)
        w._edit_item(w.marks, True)
        self.assertFalse(w.bookmarks)

    def test_invalid_document(self):
        path = self.folder / "bad.pdf"
        path.write_bytes(b"%PDF-invalid")
        with self.assertRaises(ValueError):
            pdf.PdfWindow(str(path))
        with self.assertRaises(FileNotFoundError):
            pdf.PdfWindow(str(self.folder / "missing.pdf"))

    def test_ofd_default_exports_survive_cleanup_and_reopen(self):
        import ofd
        from test_ofd import fixture as ofd_fixture
        source = self.folder / "发票原件.ofd"
        with ZipFile(source, "x") as package:
            for name, data in ofd_fixture().items():
                package.writestr(name, data)
        original = source.read_bytes()
        with tempfile.TemporaryDirectory(prefix="qianqianview-ofd-") as tmp:
            preview = Path(tmp) / "temporary.pdf"
            ofd.convert(str(source), str(preview))
            w = pdf.PdfWindow(str(preview), source_ofd=str(source))
            self.assertEqual(w.source_path, source.resolve())
            self.assertIn(source.name, w.windowTitle())
            with patch.object(pdf.QDesktopServices, "openUrl", return_value=True) as reveal:
                w.open_folder()
                self.assertEqual(Path(reveal.call_args.args[0].toLocalFile()), self.folder)
            with patch.object(pdf.QFileDialog, "getSaveFileName",
                              side_effect=lambda *args, **kw: (args[2], "")):
                w.save_copy()
                for ext in ("txt", "png", "jpg", "docx", "pdf"):
                    self.assertEqual(w._target("导出", ext), self.folder / f"发票原件_导出.{ext}")
            with patch.object(pdf.QFileDialog, "getExistingDirectory",
                              side_effect=lambda *args: args[2]), patch.object(w, "_ask_pages", return_value=[0, 1]):
                w.split_pdf()
            self.assertEqual(list(preview.parent.iterdir()), [preview])
            w.go(1)
            w.toggle_mark()
            identity = w.key
            w.close()
        self.assertFalse(preview.exists())
        for filename, count in [("发票原件_副本.pdf", 2), ("发票原件_0001.pdf", 1), ("发票原件_0002.pdf", 1)]:
            with PdfReader(self.folder / filename) as output:
                self.assertEqual(len(output.pages), count)
        with tempfile.TemporaryDirectory(prefix="qianqianview-ofd-") as tmp:
            second = Path(tmp) / "second.pdf"
            ofd.convert(str(source), str(second))
            reopened = pdf.PdfWindow(str(second), source_ofd=str(source))
            self.assertEqual(reopened.key, identity)
            self.assertEqual(reopened.current, 1)
            self.assertEqual(list(reopened.bookmarks), [1])
            reopened.close()
        self.assertEqual(source.read_bytes(), original)

    def test_reject_temporary_tree_for_all_output_paths(self):
        # Preview folder name is arbitrary here. The active path must be protected
        # even when it is outside the system temp directory's reserved prefixes.
        preview_dir = self.folder / "ephemeral"
        child = preview_dir / "sub"
        child.mkdir(parents=True)
        preview = preview_dir / "temporary.pdf"
        fixture(preview)
        source = self.folder / "office.ofd"
        source.write_bytes(b"source")
        w = pdf.PdfWindow(str(preview), source_ofd=str(source))
        for directory in (preview_dir, child, self.folder / "elsewhere" / ".." / "ephemeral"):
            with patch.object(pdf.QFileDialog, "getSaveFileName",
                              return_value=(str(directory / "unsafe"), "")):
                for ext in ("pdf", "txt", "docx", "png", "jpg"):
                    with self.subTest(folder=directory, ext=ext), self.assertRaisesRegex(ValueError, "清理"):
                        w._target("导出", ext)
                with self.assertRaisesRegex(ValueError, "清理"):
                    w._targets([1], "png")
            with patch.object(pdf.QFileDialog, "getExistingDirectory", return_value=str(directory)):
                with self.assertRaisesRegex(ValueError, "清理"):
                    w._targets([0, 1], "pdf")
        self.assertEqual(list(child.iterdir()), [])
        w.close()
        for prefix in ("千千看图-文档-", "千千看图-批量-", "qianqianview-ofd-", "qianqianview-batch-"):
            with tempfile.TemporaryDirectory(prefix=prefix) as tmp:
                folder = Path(tmp) / "sub"
                folder.mkdir()
                with self.assertRaisesRegex(ValueError, "清理"), pdf.new_file(folder / "unsafe.txt"):
                    self.fail("Temporary file created")
                printer = pdf.QPrinter()
                printer.setOutputFormat(pdf.QPrinter.OutputFormat.PdfFormat)
                printer.setOutputFileName(str(folder / "print.pdf"))
                with self.assertRaisesRegex(ValueError, "清理"):
                    pdf.print_pages(None, printer, [0])
                self.assertEqual(list(folder.iterdir()), [])
        with pdf.new_file(self.folder / "safe.txt") as file:
            file.write(b"safe")
        self.assertEqual((self.folder / "safe.txt").read_bytes(), b"safe")

    def test_independent_readers_and_close(self):
        from PySide6.QtCore import QCoreApplication, QEvent
        from shiboken6 import isValid
        first = self.window()
        second_path = self.folder / "second.pdf"
        fixture(second_path, 3)
        second = pdf.PdfWindow(str(second_path))
        second.show()
        second.activateWindow()
        QTest.qWait(150)
        first.go(3)
        second.go(1)
        first.activateWindow()
        self.app.processEvents()
        first.toggle_mark()
        self.assertTrue(first.isActiveWindow())
        self.assertFalse(second.bookmarks)
        second.activateWindow()
        self.app.processEvents()
        self.assertTrue(second.isActiveWindow())
        first.rotate(90)
        first.close()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.assertFalse(isValid(first))
        QTest.qWait(150)
        self.assertEqual(second.rotation, 0)
        self.assertEqual(second.current, 1)
        self.assertIn("Sample 2", second._page_text(1))
        self.assertTrue(second.visible)
        reopened = pdf.PdfWindow(str(self.source))
        self.assertEqual(reopened.current, 3)
        self.assertEqual(list(reopened.bookmarks), [3])
        reopened.close()

    def test_batch_print_entry_points(self):
        from batch import BatchDialog
        reader = self.window()
        observed = []
        def inspect_dialog(dialog):
            observed.append((dialog.mode, dialog.print_cols.value(), dialog.print_rows.value(),
                             list(map(str, dialog._paths))))
            return 0
        with patch.object(BatchDialog, "exec", inspect_dialog):
            reader.batch_print()
            reader.batch_print(True)
        self.assertEqual(observed, [("print", 1, i, [str(self.source)]) for i in (1, 2)])
        reader.classic = True
        with patch("invoice.show") as show:
            reader.batch_print(True)
            show.assert_called_once_with(reader, str(self.source))

    def test_tabs_detach_switch_close_and_reject_bad_input(self):
        from PySide6.QtCore import Qt, QEvent
        from shiboken6 import isValid
        other = self.folder / "second.pdf"
        fixture(other, 3)
        host = pdf.open_document(self.source)
        first = host.tabs.currentWidget()
        first.go(3)
        self.assertIs(pdf.open_document(other), host)
        second = host.tabs.currentWidget()
        QTest.qWait(150)
        self.assertEqual(host.tabs.count(), 2)
        self.assertIs(host.open_path(other), second)
        self.assertEqual(host.tabs.count(), 2)
        with self.assertRaises(FileNotFoundError):
            host.open_path(self.folder / "missing.pdf")
        self.assertEqual(host.tabs.count(), 2)
        QTest.keyClick(second.view, Qt.Key.Key_1, Qt.KeyboardModifier.ControlModifier)
        self.assertEqual(second.fit, None)
        self.assertEqual(first.fit, "page")
        QTest.keyClick(second.view, Qt.Key.Key_Tab, Qt.KeyboardModifier.ControlModifier)
        self.assertIs(host.tabs.currentWidget(), first)
        with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.No):
            self.assertFalse(host.close())
        self.assertEqual(host.tabs.count(), 2)
        detached = host.detach(0)
        QTest.qWait(80)
        self.assertIs(detached.tabs.currentWidget(), first)
        self.assertIs(host.tabs.currentWidget(), second)
        self.assertEqual(first.current, 3)
        detached.close()
        self.app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.assertFalse(isValid(first))
        self.assertTrue(isValid(second))
        host.open_path(self.source)
        host.close_others(0)
        self.assertEqual(host.tabs.count(), 1)
        self.assertIn("Sample 2", second._page_text(1))
        second.close_document()
        self.app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.assertFalse(isValid(host))

    def test_tabs_open_ofd_source_and_cleanup(self):
        from test_ofd import fixture as ofd_fixture
        source = self.folder / "发票.ofd"
        with ZipFile(source, "x") as package:
            for name, data in ofd_fixture().items():
                package.writestr(name, data)
        owner = pdf.QWidget()
        history = []
        owner.record = history.append
        host = pdf.open_document(source, owner)
        tab = host.tabs.currentWidget()
        cache = tab.path.parent
        self.assertTrue(cache.name.startswith("千千看图-文档-"))
        self.assertEqual(tab.source_path, source)
        self.assertEqual(history, [str(source)])
        self.assertEqual(tab.count, 2)
        self.assertIsNot(pdf.open_document(self.source, owner, separate=True), host)
        host.close_tab(0)
        self.assertFalse(cache.exists())
        for win in self.app.topLevelWidgets():
            if isinstance(win, pdf.PdfTabs) and win.parentWidget() is owner:
                win.close()
        owner.close()

    def test_main_window_routes_pdf_compatible_ai_and_reports_postscript(self):
        import main
        from PySide6.QtCore import QEvent
        compatible = self.folder / "illustration.ai"
        compatible.write_bytes(self.original)
        legacy = self.folder / "legacy.AI"
        legacy.write_bytes(b"%!PS-Adobe-3.0 EPSF-3.0\n%%Creator: Illustration\n%%EOF")
        settings = QSettings(str(self.folder / "viewer.ini"), QSettings.Format.IniFormat)
        settings.setValue("options/global", False)
        with patch.object(main.Hotkey, "bind"), patch.object(main, "message") as message:
            owner = main.Viewer(settings)
            owner.setAttribute(pdf.Qt.WidgetAttribute.WA_DontShowOnScreen)
            owner.show()
            try:
                owner.open_paths([str(compatible)])
                self.app.processEvents()
                message.assert_not_called()
                group = owner.findChild(pdf.PdfTabs)
                self.assertIsNotNone(group)
                tab = group.tabs.currentWidget()
                self.assertEqual(tab.source_path, compatible)
                self.assertIn("PDF 兼容预览", tab.windowTitle())
                self.assertIn("Sample 1", tab._page_text(0))
                self.assertEqual(group.tabs.count(), 1)
                owner.open_paths([str(legacy)])
                message.assert_called_once()
                self.assertIn("仅支持含 PDF 兼容内容的 AI", str(message.call_args.args[1]))
                self.assertEqual(group.tabs.count(), 1)
                self.assertIs(group.tabs.currentWidget(), tab)
                self.assertNotIn(str(legacy), owner.recent)
                group.close()
            finally:
                owner.close()
                owner.deleteLater()
                self.app.sendPostedEvents(None, QEvent.Type.DeferredDelete)

    def test_embedded_notes_filter_edit_remove_export_and_restore(self):
        marked = self.folder / "marked.pdf"
        dest = self.folder / "new.pdf"
        source_notes = [[0, "高亮", [20, 330, 135, 360], "原高亮"],
                        [0, "下划线", [30, 50, 130, 80], "原下划线"],
                        [1, "笔记", [10, 10, 40, 40], "原笔记"]]
        pdf.save_annotated(self.source, marked, source_notes, {})
        original = marked.read_bytes()
        w = pdf.PdfWindow(str(marked))
        w.show()
        QTest.qWait(190)
        self.assertEqual(len(w.embedded), 3)
        self.assertEqual(len(w.rows), 3)
        menu = pdf.QMenu()
        item = w.note_items[0]
        w._note_menu(menu, w.view.mapFromScene(item.sceneBoundingRect().center()))
        self.assertIn("编辑批注", [a.text() for a in menu.actions()])
        w.note_filter.setCurrentText("笔记")
        self.assertEqual(len(w.rows), 1)
        w.annotations.setCurrentRow(0)
        with patch.object(pdf.QInputDialog, "getMultiLineText", return_value=("新笔记", True)):
            w._edit_item(w.annotations)
        self.assertEqual(w.rows[0][1][3], "新笔记")
        path = self.folder / "notes.json"
        with patch.object(w, "_target", return_value=path):
            w.export_notes()
        exported = json.loads(path.read_text("utf-8"))
        self.assertEqual(len(exported), 1)
        self.assertEqual(exported[0]["text"], "新笔记")
        self.assertEqual(exported[0]["page"], 2)
        w.note_filter.setCurrentText("高亮")
        w.annotations.setCurrentRow(0)
        w._edit_item(w.annotations, True)
        self.assertFalse(w.rows)
        self.assertEqual(len(w.note_items), 2)
        w.note_filter.setCurrentText("原有批注")
        self.assertEqual(len(w.rows), 2)
        with patch.object(w, "_target", return_value=dest):
            w.save_copy()
        with PdfReader(dest) as reader:
            self.assertEqual(len(reader.pages[0].annotations), 1)
            self.assertEqual(reader.pages[0].annotations[0].get_object()["/Subtype"], "/Underline")
            self.assertEqual(reader.pages[1].annotations[0].get_object()["/Contents"], "新笔记")
        w.close()
        w = pdf.PdfWindow(str(marked))
        self.assertEqual(len(w.rows), 2)
        with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes):
            w.reset_edits()
        self.assertEqual(len(w.rows), 3)
        self.assertEqual(w.rows[2][1][3], "原笔记")
        self.assertEqual(marked.read_bytes(), original)
        w.close()

    def test_menu_scale_defaults_copy_and_preview(self):
        w = self.window()
        choices = {w.level.itemText(i) for i in range(w.level.count())}
        self.assertTrue({"25%", "50%", "85%", "100%", "115%", "125%", "150%", "200%", "400%"} <= choices)
        w._set_default("width")
        self.assertEqual(w.fit, "width")
        w._thumb_zoom(24)
        self.assertEqual(w.thumbs.iconSize().width(), 119)
        w._thumb_zoom(-24)
        self.assertEqual(w.thumbs.iconSize().width(), 95)
        with patch.object(w, "_copy") as copy:
            w.select_all()
            w.copy_selection()
            self.assertIn("Sample 5 text", copy.call_args.args[0])
        w.close()
        w = pdf.PdfWindow(str(self.source))
        self.assertEqual(w.fit, "width")
        w.close()

    def test_word_layout_mixed_raster_table_and_blank(self):
        source = self.folder / "mixed.pdf"
        mixed_fixture(self.source, source)
        with pdf.closing(pdf.pdfium.PdfDocument(source)) as doc:
            for mode, images, tables in (("both", 3, 1), ("layout", 3, 0), ("text", 1, 1)):
                path = self.folder / f"{mode}.docx"
                self.assertEqual(pdf.export_docx(doc, [0, 1, 2], path, mode=mode), images)
                with ZipFile(path) as package:
                    root = ET.fromstring(package.read("word/document.xml"))
                    self.assertEqual(len(root.findall(".//{*}drawing")), images)
                    self.assertEqual(len(root.findall(".//{*}tbl")), tables)
                    if tables:
                        self.assertEqual([t.text for t in root.findall(".//{*}tbl//{*}t")],
                                         ["Price", "Total", "42", "84"])
                        self.assertTrue(any(t.text == "Notes" for t in root.findall(".//{*}t")))
                    if mode != "text":
                        image = pdf.QImage.fromData(package.read("word/media/page-2.png"))
                        self.assertEqual(image.width(), 930)
                        red = image.pixelColor(240, 630)
                        self.assertGreater(red.red(), 220)
                        self.assertLess(red.green(), 30)
            with self.assertRaises(ValueError):
                pdf.export_docx(doc, [0], self.folder / "bad.docx", mode="unknown")

    def test_pdf_menu_shortcuts_and_reading_actions(self):
        from PySide6.QtCore import Qt
        w = self.window()
        keys = {shortcut.toString() for action in w.actions() for shortcut in action.shortcuts()}
        self.assertTrue({"Ctrl+T", "Ctrl+O", "Ctrl+S", "Ctrl+P", "Ctrl+A", "Ctrl+C", "Ctrl+0",
                         "Ctrl+1", "Ctrl+2", "F1", "F11", "Ctrl+Shift+-", "Ctrl+Shift++"} <= keys)
        with patch("integration.show") as show:
            w.associations()
            show.assert_called_once_with(w)
        with patch.object(QMessageBox, "information") as info:
            w.reader_help()
            info.assert_called_once()
        w.pin.trigger()
        self.assertTrue(w.windowFlags() & Qt.WindowType.WindowStaysOnTopHint)
        w.pin.trigger()
        self.assertFalse(w.windowFlags() & Qt.WindowType.WindowStaysOnTopHint)
        w._full_screen()
        self.assertTrue(w.isFullScreen())
        w.escape()
        self.assertFalse(w.isFullScreen())
        for tone in ("默认", "护眼绿", "夜间", "羊皮纸"):
            w.set_tone(tone)
            self.assertTrue(w.tones[tone].isChecked())
        w.toggle_mark()
        with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes):
            w._clear_marks()
        self.assertFalse(w.bookmarks)
        layouts = []
        class TestMenu(pdf.QMenu):
            def exec(self, *args):
                layouts.append([action.text() for action in self.actions()])
        with patch.object(pdf, "QMenu", TestMenu):
            w._canvas_menu(pdf.QPoint(2, 2))
            w._thumb_menu(pdf.QPoint(2, 2))
        self.assertIn("复制所选内容", layouts[0])
        self.assertIn("批量打印…", layouts[0])
        self.assertEqual(layouts[1], ["放大预览页面", "缩小预览页面"])


if __name__ == "__main__":
    unittest.main()

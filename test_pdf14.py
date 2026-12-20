"""Editable scan export and coordinate-aware document search."""
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
import xml.etree.ElementTree as ET
from zipfile import ZipFile

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication, QMessageBox

import pdfdesk as pdf
from test_pdfdesk import fixture


def ruled(merge=False, incomplete=False):
    """3 by 3 ruled sheet, with optional merged heading and row labels."""
    im = pdf.QImage(400, 320, pdf.QImage.Format_RGB32)
    im.fill(pdf.Qt.white)
    draw = pdf.QPainter(im)
    draw.setPen(pdf.QPen(pdf.Qt.black, 2))
    for y in (70, 130, 190, 250):
        draw.drawLine(140 if merge and y == 190 else 40, y, 360, y)
    for x in (40, 140, 250, 360):
        start = 130 if merge and x == 250 else 70
        draw.drawLine(x, start, x, 210 if incomplete and x == 360 else 250)
    draw.end()
    return im


def positioned(items):
    text, locations = "", []
    for value, x, y in items:
        if text:
            text += " "
        locations.append((len(text), len(text) + len(value),
                          (x/400, y/320, (x+36)/400, (y+20)/320)))
        text += value
    return text, locations


def contents(filename):
    with ZipFile(filename) as package:
        return ET.fromstring(package.read("word/document.xml"))


class ScanFlow(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.source = self.base / "示例.pdf"
        self.output = self.base / "可编辑.docx"
        fixture(self.source, 2)
        settings = lambda: QSettings(str(self.base / "test.ini"), QSettings.IniFormat)
        self.enterContext(patch.object(pdf, "QSettings", settings))
        self.warnings = self.enterContext(patch.object(QMessageBox, "warning"))

    def reader(self):
        reader = pdf.PdfWindow(str(self.source))
        reader.show()
        self.app.processEvents()
        self.addCleanup(reader.close)
        return reader

    def test_editable_grid_preserves_empty_cells_and_outside_text(self):
        text, spans = positioned([("<总表&>", 50, 20), ("单价", 45, 88),
                                  ("金额", 260, 87), ("75", 278, 157), ("末行", 45, 277)])
        with pdf.closing(pdf.pdfium.PdfDocument(self.source)) as doc, \
                patch.object(pdf, "render_page", return_value=ruled()):
            count = pdf.export_docx(doc, [0], self.output, mode="reflow",
                                    recognize=lambda *_: (text, spans))
        self.assertEqual(count, 0)
        data = contents(self.output)
        self.assertEqual(len(data.findall(".//{*}sectPr")), 1)
        self.assertEqual(len(data.findall(".//{*}tr")), 3)
        cells = data.findall(".//{*}tc")
        self.assertEqual(len(cells), 9)
        self.assertEqual(["".join(cell.itertext()) for cell in cells],
                         ["单价", "", "金额", "", "", "75", "", "", ""])
        self.assertEqual([el.text for el in data.findall(".//{*}t")],
                         ["<总表&>", "单价", "金额", "75", "末行"])
        self.assertFalse(data.findall(".//{*}drawing"))

    def test_rectangular_merges_keep_text_once(self):
        text, spans = positioned([("标题", 167, 83), ("跨行", 65, 191),
                                  ("甲", 155, 149), ("乙", 280, 211)])
        xml = pdf._editable_scan(ruled(merge=True), (8000, 6400), text, spans)
        root = ET.fromstring('<w:body xmlns:w="urn:test">' + xml + '</w:body>')
        self.assertEqual(len(root.findall(".//{*}gridSpan")), 1)
        self.assertEqual([next(iter(e.attrib.values())) for e in root.findall(".//{*}vMerge")],
                         ["restart", "continue"])
        self.assertEqual([e.text for e in root.findall(".//{*}t")], ["标题", "跨行", "甲", "乙"])

    def test_missing_ambiguous_or_crossing_borders_fall_back_to_paragraphs(self):
        text, spans = positioned([("甲", 45, 88), ("乙", 130, 88)])
        for im in (ruled(incomplete=True), ruled()):
            xml = pdf._editable_scan(im, (8000, 6400), text, spans)
            self.assertNotIn("<w:tbl>", xml)
            self.assertIn("甲", xml)
            self.assertIn("乙", xml)
            self.assertIn("<w:tab ", xml)
        im.fill(pdf.Qt.black)
        self.assertIsNone(pdf._scan_grid(im))
        im.fill(pdf.Qt.white)
        self.assertIsNone(pdf._scan_grid(im))

    def test_explicit_reflow_scans_text_pages_in_order_and_preserves_empty_image(self):
        calls = []

        def scan(image, index):
            calls.append((index, image.width(), image.height()))
            return positioned([("重新识别", 65, 20)]) if index else ("", ())

        with pdf.closing(pdf.pdfium.PdfDocument(self.source)) as doc:
            self.assertEqual(pdf.export_docx(doc, [1, 0], self.output, 90, mode="reflow", recognize=scan), 1)
            self.assertEqual(calls, [(1, 1200, 930), (0, 1200, 900)])
            with self.assertRaises(FileExistsError):
                pdf.export_docx(doc, [0], self.output, mode="reflow", recognize=scan)
            self.assertEqual(len(calls), 2)
        data = contents(self.output)
        self.assertEqual(len(data.findall(".//{*}sectPr")), 2)
        self.assertEqual(len(data.findall(".//{*}drawing")), 1)
        self.assertEqual([el.text for el in data.findall(".//{*}t")], ["重新识别"])
        self.assertIn("landscape", data.find(".//{*}pgSz").attrib.values())

    def test_copy_permission_cancel_and_missing_ocr_protect_outputs(self):
        with pdf.closing(pdf.pdfium.PdfDocument(self.source)) as doc:
            with self.assertRaisesRegex(ValueError, "GPU"):
                pdf.export_docx(doc, [0], self.output, mode="reflow")
            with patch.object(pdf.raw, "FPDF_GetDocPermissions", return_value=0), \
                    patch.object(pdf, "render_page") as render:
                with self.assertRaises(PermissionError):
                    pdf.export_docx(doc, [0], self.output, mode="reflow", recognize=lambda *_: "")
                render.assert_not_called()
            with patch("vision.recognize", side_effect=InterruptedError("取消")) as scan:
                with self.assertRaises(InterruptedError):
                    pdf.export_docx(doc, [0], self.output, mode="reflow", recognize=scan)
        self.assertFalse(self.output.exists())

    def test_lookup_positions_copy_selection_and_rotation(self):
        w = self.reader()
        w.search.setText("Sample")
        w.find()
        self.assertTrue(w.markers)
        w.selection = "Sample"
        expected = positioned([("🌄", 30, 24), ("编号", 180, 24), ("A55", 250, 24), ("末行", 75, 232)])

        def recognize(image, *, regions):
            regions.extend(expected[1])
            return expected[0]

        with patch.object(w, "_ask_pages", return_value=[1, 0]), \
                patch("vision.recognize", side_effect=recognize) as call:
            w.scan_action.trigger()
            self.assertEqual(call.call_count, 2)
        self.assertIsNone(w.found)
        self.assertFalse(w.markers)
        self.assertFalse(w.selection)
        self.assertEqual(set(w.read_regions), {0, 1})
        self.assertEqual(list(w.read_pages), [1, 0])
        w.search.setText("编号 A55")
        for direction, page in [(1, 1), (1, 0), (-1, 1)]:
            w.find(direction)
            self.assertEqual(w.current, page)
            self.assertEqual(w.read_text.textCursor().selectedText(), "编号 A55")
            self.assertEqual(len(w.markers), 2)
            rect = w.rects[page]
            self.assertAlmostEqual(w.markers[0].rect().left(), rect.left()+rect.width()*180/400)
            self.assertAlmostEqual(w.markers[1].rect().top(), rect.top()+rect.height()*24/320)
        w._layout()
        self.assertEqual(len(w.markers), 2)
        with patch.object(w, "_copy") as copy:
            w.copy_area(w.markers[1].rect())
            copy.assert_called_once_with("A55")
            w.copy_area(w.rects[1])
            self.assertEqual(copy.call_args.args[0], expected[0])
        w.rotate(90)
        self.assertFalse(w.read_regions)
        self.assertFalse(w.markers)
        self.assertFalse(w.selection)
        self.warnings.assert_not_called()

    def test_text_layers_still_win_by_default_and_cancellation_keeps_positions(self):
        w = self.reader()
        with patch.object(w, "_ask_pages", return_value=[0]), \
                patch("vision.recognize") as call:
            w.read_action.trigger()
            call.assert_not_called()
            self.assertEqual(w.read_regions, {})
            self.assertEqual(w.read_pages[0], ("Sample 1 text", False))
            with patch.object(pdf.DocumentExport, "recognize", return_value=positioned([("编号", 77, 66)])):
                w.scan_action.trigger()
            saved = dict(w.read_regions)
            self.assertTrue(saved)
            with patch.object(pdf.DocumentExport, "check_cancel", side_effect=InterruptedError("取消")):
                w.scan_action.trigger()
            self.assertEqual(w.read_regions, saved)
            with patch.object(pdf.raw, "FPDF_GetDocPermissions", return_value=0):
                w.scan_action.trigger()
            call.assert_not_called()
            self.assertIn("未允许复制", self.warnings.call_args.args[2])
            self.assertEqual(w.read_regions, saved)
            w.clear_read_pages()
            self.assertFalse(w.read_regions)

    def test_reflow_option_and_output_through_reader(self):
        w = self.reader()
        choice = "原页可编辑（整页识别文字与表格）"
        result = positioned([("清单", 50, 55)])
        with patch.object(pdf.QInputDialog, "getItem", return_value=(choice, True)) as select, \
                patch.object(w, "_ask_pages", return_value=[0]), \
                patch.object(w, "_target", return_value=self.output), \
                patch.object(pdf.DocumentExport, "recognize", return_value=result), \
                patch.object(QMessageBox, "exec", return_value=0):
            w.save_word()
        self.assertIn(choice, select.call_args.args[3])
        self.assertEqual(len(select.call_args.args[3]), 6)
        self.assertEqual(contents(self.output).find(".//{*}t").text, "清单")
        self.warnings.assert_not_called()


if __name__ == "__main__":
    unittest.main()

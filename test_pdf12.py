"""Viewer acceptance checks with private input files, settings and output directories."""
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
import xml.etree.ElementTree as ET
from unittest.mock import patch
from zipfile import ZipFile

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent, QSettings, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMessageBox
from pypdf import PdfReader, PdfWriter
from pypdf.generic import DictionaryObject, NameObject

import pdfdesk as pdf
import pdfsave
from test_pdfdesk import fixture


class DocumentFlow(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.path = self.base / "批注文档.pdf"
        self.other = self.base / "另一份.pdf"
        fixture(self.path, 4)
        fixture(self.other, 1)
        self.original = self.path.read_bytes()
        settings = lambda: QSettings(str(self.base / "local.ini"), QSettings.IniFormat)
        self.enterContext(patch.object(pdf, "QSettings", settings))
        self.warning = self.enterContext(patch.object(QMessageBox, "warning"))
        self.owner = pdf.QWidget()
        self.owner.recent = [str(self.path), "keep.png", str(self.other)]
        self.owner.settings = settings()
        self.owner.update_recent = lambda: None
        self.host = pdf.PdfTabs(self.owner)
        self.host.setAttribute(Qt.WA_DontShowOnScreen, True)
        self.w = self.host.open_path(self.path)
        self.host.show()
        self.app.processEvents()
        self.area = self.w.rects[0].adjusted(10, 30, -150, -315)

    def tearDown(self):
        with patch.object(QMessageBox, "question", return_value=QMessageBox.Yes), \
                patch.object(pdf.PdfWindow, "confirm_close", return_value=True):
            for window in self.app.topLevelWidgets():
                if isinstance(window, pdf.PdfTabs) and window.parentWidget() is self.owner:
                    window.close()
        self.owner.close()
        self.app.sendPostedEvents(None, QEvent.DeferredDelete)
        self.app.processEvents()

    def test_recent_keeps_full_path_in_narrow_view(self):
        long_path = str(self.base / ("测试目录" * 40) / "文档.pdf")
        self.owner.recent = [long_path]
        home = self.host.new_tab()
        self.host.resize(640, 480)
        self.host.show()
        pdf.QApplication.processEvents()
        item = home.items.item(0)
        self.assertEqual(home.items.horizontalScrollBarPolicy(), pdf.Qt.ScrollBarAlwaysOff)
        self.assertEqual(home.items.textElideMode(), pdf.Qt.ElideMiddle)
        self.assertEqual(item.toolTip(), long_path)
        self.assertEqual(item.data(pdf.Qt.UserRole), long_path)

    def test_new_tab_recent_clear_and_reuse(self):
        home = self.host.new_tab()
        self.assertEqual(self.host.tabs.count(), 2)
        self.assertIs(self.host.new_tab(), home)
        self.assertEqual(home.items.count(), 2)
        with patch.object(pdf.QFileDialog, "getOpenFileNames", return_value=([], "")):
            self.host._pick()
        self.assertIs(self.host.tabs.currentWidget(), home)
        with self.assertRaises(FileNotFoundError):
            self.host.open_path(self.base / "missing.pdf")
        self.assertIs(self.host.tabs.currentWidget(), home)
        home.items.itemActivated.emit(home.items.item(0))
        self.assertEqual(self.host.tabs.count(), 1)
        self.assertIs(self.host.tabs.currentWidget(), self.w)
        home = self.host.new_tab()
        home.clear.click()
        self.assertEqual(self.owner.recent, ["keep.png"])
        self.assertFalse(home.clear.isEnabled())
        self.assertEqual(home.items.count(), 1)
        with patch.object(pdf.QFileDialog, "getOpenFileNames", return_value=([str(self.other)], "")):
            self.host._pick()
        self.assertEqual(self.host.tabs.count(), 2)
        self.assertEqual(self.host.tabs.currentWidget().source_path, self.other)
        self.warning.assert_not_called()

    def test_toolbar_modes_and_bookmark_controls(self):
        w = self.w
        w.side.setCurrentWidget(w.mark_panel)
        self.assertFalse(w.clear_marks.isEnabled())
        w.add_mark.click()
        self.assertEqual(w.bookmarks, {0: "第 1 页"})
        self.assertFalse(w.add_mark.isEnabled())
        w.go(2)
        w.add_mark.click()
        self.assertEqual(len(w.bookmarks), 2)
        w.marks.setCurrentRow(0)
        self.assertTrue(w.remove_mark.isEnabled())
        w.remove_mark.click()
        self.assertEqual(w.bookmarks, {2: "第 3 页"})
        with patch.object(QMessageBox, "question", return_value=QMessageBox.Yes):
            w.clear_marks.click()
        self.assertFalse(w.bookmarks)
        actions = {a.text(): a for a in w.more.actions()}
        actions["双页视图"].trigger()
        self.assertEqual(w.mode.currentText(), "双页")
        actions["单页视图"].trigger()
        self.assertEqual(w.mode.currentText(), "单页")
        actions["下划线"].trigger()
        self.assertEqual(w.select_mode.currentIndex(), 4)
        self.assertEqual([a.text() for a in w.print_menu.actions()],
                         ["打印…", "发票打印（一页两张）…", "批量打印…"])
        self.assertIn("全屏阅读", actions)
        w._full_screen()
        self.assertEqual(w.full_action.text(), "退出全屏")
        w._full_screen()
        self.assertEqual(w.full_action.text(), "全屏阅读")

    def classic_reader(self, path=None):
        self.owner.config = {"classic": True}
        host = pdf.PdfTabs(self.owner)
        host.setAttribute(Qt.WA_DontShowOnScreen, True)
        reader = host.open_path(path or self.path)
        host.resize(1180, 780)
        host.show()
        QTest.qWait(160)
        return reader

    def test_classic_navigation_and_preview(self):
        w = self.classic_reader()
        self.assertTrue(w.side.isHidden())
        self.assertEqual(list(w.side_buttons), ["目录", "书签", "预览", "注释"])
        w.side_buttons["预览"].click()
        QTest.qWait(120)
        self.assertTrue(w.thumbs.isVisible())
        self.assertIn(0, w.thumb_pages)
        original = w.thumbs.iconSize()
        w.thumb_plus.click()
        self.assertGreater(w.thumbs.iconSize().width(), original.width())
        w.thumb_minus.click()
        self.assertEqual(w.thumbs.iconSize(), original)
        w.thumbs.setCurrentRow(1)
        self.assertEqual(w.current, 1)
        w.double_action.trigger()
        self.assertTrue(w.continuous)
        self.assertEqual(w.columns, 2)
        self.assertTrue(w.double_action.isChecked())
        self.assertEqual(w.current, 1)
        self.assertEqual(w.rects[0].top(), w.rects[1].top())
        self.assertGreater(w.rects[2].top(), w.rects[0].bottom())
        w.single_action.trigger()
        self.assertTrue(w.continuous)
        self.assertEqual(w.columns, 1)
        w.side_buttons["预览"].click()
        self.assertTrue(w.side.isHidden())
        w.side_action.trigger()
        self.assertTrue(w.thumbs.isVisible())
        w.side_buttons["书签"].click()
        self.assertTrue(w.mark_panel.isVisible())
        w.side_buttons["注释"].click()
        self.assertTrue(w.annotation_panel.isVisible())
        w.mode.setCurrentIndex(0)
        w.double_action.trigger()
        self.assertFalse(w.continuous)
        self.assertEqual(list(w.rects), [0, 1])

    def test_float_button_returns_to_top(self):
        w = self.classic_reader()
        w.go(3)
        self.assertTrue(w.view.return_top.isVisible())
        self.assertTrue(w.view.viewport().rect().contains(w.view.return_top.geometry()))
        w.view.return_top.click()
        self.assertEqual(w.current, 0)
        self.assertTrue(w.view.return_top.isHidden())

    def test_readable_and_scanned_pages_keep_order_and_orientation(self):
        source = self.base / "图文.pdf"
        word = self.base / "图文.docx"
        text = self.base / "图文.txt"
        with PdfWriter() as writer:
            writer.append(self.other)
            writer.add_blank_page(420, 210)
            writer.add_blank_page(300, 300)
            writer.write(source)
        calls = []

        def recognize(image, page):
            calls.append((page, image.width(), image.height()))
            return "千千看图 <文本>&\x00\n第二行" if page == 1 else " "

        with pdf.closing(pdf.pdfium.PdfDocument(source)) as doc:
            self.assertEqual(pdf.export_docx(doc, [1, 0, 2], word, mode="both", recognize=recognize), 3)
            self.assertEqual(calls, [(1, 1260, 630), (2, 900, 900)])
            with ZipFile(word) as package:
                root = ET.fromstring(package.read("word/document.xml"))
                self.assertEqual(len(root.findall(".//{*}drawing")), 3)
                self.assertEqual(len(root.findall(".//{*}sectPr")), 5)
                self.assertIn("landscape", root.find(".//{*}pgSz").attrib.values())
                lines = [t.text for t in root.findall(".//{*}t")]
                self.assertEqual(lines[1:3], ["千千看图 <文本>&", "第二行"])
                self.assertEqual(lines[-1], "Sample 1 text")
            calls.clear()
            self.assertEqual(pdf.export_text(doc, [1, 0, 2], text, rotation=90, recognize=recognize), 2)
            self.assertEqual(calls, [(1, 630, 1260), (2, 900, 900)])
            result = text.read_text("utf-8")
            self.assertLess(result.index("千千看图"), result.index("Sample"))
            self.assertIn("此页未识别到文字", result)
            self.assertNotIn("\x00", result)
            self.assertRaises(FileExistsError, pdf.export_text, doc, [2], text, recognize=recognize)
            self.assertEqual(text.read_text("utf-8"), result)
            self.assertEqual(len(calls), 2)
            empty = self.base / "空白.txt"
            self.assertRaises(ValueError, pdf.export_text, doc, [2], empty, recognize=recognize)
            self.assertFalse(empty.exists())

    def test_scan_error_cancel_and_no_copy_rollback(self):
        source = self.base / "扫描件.pdf"
        with PdfWriter() as writer:
            writer.append(self.other)
            writer.add_blank_page(215, 290)
            writer.write(source)
        with pdf.closing(pdf.pdfium.PdfDocument(source)) as doc:
            for convert, suffix in ((pdf.export_text, ".txt"), (pdf.export_docx, ".docx")):
                dest = self.base / ("扫描识字" + suffix)
                with pdf.DocumentExport(self.w, [0, 1], "识别") as task:
                    with patch("vision.recognize", side_effect=ValueError("显卡错误")) as infer:
                        with self.assertRaisesRegex(RuntimeError, "第 2 页 GPU 识别失败"):
                            convert(doc, task, dest, recognize=task.recognize)
                        infer.assert_called_once()
                self.assertFalse(dest.exists())
                with pdf.DocumentExport(self.w, [0, 1], "识别") as task:
                    pdf.QTimer.singleShot(0, task.cancel.click)
                    with self.assertRaises(InterruptedError):
                        convert(doc, task, dest, recognize=task.recognize)
                    self.assertTrue(task.cancelled)
                self.assertFalse(dest.exists())
                with patch.object(pdf.raw, "FPDF_GetDocPermissions", return_value=0), \
                        patch("vision.recognize") as infer:
                    with self.assertRaises(PermissionError):
                        convert(doc, [1], dest, recognize=infer)
                    infer.assert_not_called()
                self.assertFalse(dest.exists())

    def test_text_export_ui_sends_only_scans_to_recognition(self):
        target = self.base / "可编辑文字.txt"
        with patch.object(pdf.QInputDialog, "getItem", return_value=("自动识别扫描页", True)), \
                patch.object(self.w, "_ask_pages", return_value=[1, 0]), \
                patch.object(self.w, "_target", return_value=target), \
                patch.object(pdf, "page_text", side_effect=["", "已有文字"]), \
                patch("vision.recognize", return_value="千千看图") as infer, \
                patch.object(QMessageBox, "exec", return_value=0):
            self.w.save_text()
            infer.assert_called_once()
        self.assertEqual(target.read_text("utf-8"), "第 2 页\n千千看图\n\n第 1 页\n已有文字\n\n")
        self.warning.assert_not_called()

    def test_reader_scanned_pages_user_trigger_and_mixed_search(self):
        path = self.base / "扫描阅读.pdf"
        with PdfWriter() as writer:
            writer.append(self.other)
            writer.add_blank_page(360, 220)
            writer.add_blank_page(360, 220)
            writer.write(path)
        original = path.read_bytes()
        w = self.classic_reader(path)
        with patch("vision.recognize", return_value="🌄 Sample 标题\nsample 第二行") as infer:
            w.search.setText("标题")
            w.find()
            self.assertIsNone(w.found)
            self.assertIsNone(w.scan_panel)
            infer.assert_not_called()
            with patch.object(pdf.QInputDialog, "getText", return_value=("2,1", True)):
                w.read_action.trigger()
            infer.assert_called_once()
            self.assertTrue(w.scan_panel.isVisible())
            self.assertTrue(w.results_action.isEnabled())
            self.assertEqual(list(w.read_pages), [1, 0])
            self.assertEqual(w.current, 1)
            self.assertEqual(w.read_page.currentData(), 1)
            self.assertIn("标题", w.read_text.toPlainText())
            w.find()
            self.assertEqual(w.read_text.textCursor().selectedText(), "标题")
            self.assertFalse(w.markers)
            w.scan_panel.close()
            self.assertTrue(w.scan_panel.isHidden())
            w.search.setText("sample")
            for direction, expected in ((1, (1, 2, 6)), (1, (1, 12, 6)), (1, (0, 0, 6)),
                                        (-1, (1, 12, 6)), (-1, (1, 2, 6)), (-1, (0, 0, 6))):
                w.find(direction)
                self.assertEqual(w.found, expected)
                self.assertEqual(w.current, expected[0])
                self.assertTrue(w.scan_panel.isVisible())
                if w.current:
                    self.assertEqual(w.read_text.textCursor().selectedText().lower(), "sample")
                else:
                    self.assertTrue(w.markers)
            w.case.trigger()
            w.find()
            self.assertEqual(w.found, (1, 12, 6))
            self.assertEqual(w.read_text.textCursor().selectedText(), "sample")
            with patch.object(w, "_copy") as copy:
                self.assertTrue(w.copy_match.isEnabled())
                w.copy_match.click()
                copy.assert_called_once_with("sample")
                copy.reset_mock()
                w.copy_text()
                copy.assert_called_once_with("🌄 Sample 标题\nsample 第二行")
                w.copy_read_pages()
                self.assertEqual(copy.call_args.args[0], "第 2 页\n🌄 Sample 标题\nsample 第二行\n\n第 1 页\nSample 1 text")
                w.select_all()
                self.assertEqual(w.selection, "Sample 1 text\n\n🌄 Sample 标题\nsample 第二行")
            w.read_page.activated.emit(1)
            self.assertEqual(w.current, 0)
            self.assertEqual(w.read_text.toPlainText(), "Sample 1 text")
            w.rotate(90)
            self.assertFalse(w.read_pages)
            self.assertEqual(w.selection, "")
            self.assertFalse(w.results_action.isEnabled())
            self.assertTrue(w.scan_panel.isHidden())
            self.assertEqual(w.read_text.toPlainText(), "")
            self.assertFalse(w._page_text(1).strip())
            infer.assert_called_once()
        self.assertEqual(path.read_bytes(), original)
        self.warning.assert_not_called()

    def test_reader_cancel_disallowed_and_failure_preserve_prior_results(self):
        w = self.w
        with patch.object(w, "_ask_pages", return_value=[0]):
            w.read_document_text()
        before = dict(w.read_pages)
        self.assertIn(0, before)
        with patch.object(w, "_ask_pages", return_value=[1]) as ask, \
                patch.object(pdf, "page_text", return_value=""), \
                patch("vision.recognize", side_effect=RuntimeError("模拟失败")) as infer:
            with patch.object(pdf.raw, "FPDF_GetDocPermissions", return_value=0):
                w.read_document_text()
                ask.assert_not_called()
                infer.assert_not_called()
                self.assertIn("未允许复制", self.warning.call_args.args[-1])
            with patch.object(pdf.DocumentExport, "check_cancel", side_effect=InterruptedError("已取消")):
                w.read_document_text()
                infer.assert_not_called()
                self.assertEqual(w.read_pages, before)
            w.read_document_text()
            infer.assert_called_once()
            self.assertEqual(w.read_pages, before)
            self.assertIn("模拟失败", self.warning.call_args.args[-1])
        w.clear_read_pages()
        self.assertFalse(w.read_pages)

    def test_reader_copy_restricted_pdf_disables_recognition(self):
        path = self.base / "只读.pdf"
        with PdfWriter() as writer:
            writer.add_blank_page(400, 300)
            writer.encrypt("", "test-owner", permissions_flag=4)
            writer.write(path)
        w = self.host.open_path(path)
        self.assertFalse(w.can_copy)
        self.assertFalse(w.read_action.isEnabled())
        self.assertFalse(w.results_action.isEnabled())
        with patch.object(w, "_ask_pages") as ask, patch("vision.recognize") as infer:
            w.read_action.trigger()
            w.read_document_text()
            ask.assert_not_called()
            infer.assert_not_called()
            self.assertFalse(w.read_pages)
            self.assertIsNone(w.scan_panel)
            self.assertIn("未允许复制", self.warning.call_args.args[-1])

    def test_classic_zoom_levels_and_mixed_page_sizes(self):
        sample = self.base / "横图与长图.pdf"
        with PdfWriter() as writer:
            writer.add_blank_page(400, 235)
            writer.add_blank_page(240, 1300)
            writer.write(sample)
        w = self.classic_reader(sample)
        labels = [w.level.itemText(i) for i in range(w.level.count())]
        self.assertEqual(labels, ["实际大小", "适合页面", "适合宽度", "25%", "50%", "85%",
                                  "100%", "115%", "125%", "150%", "200%", "400%"])
        self.assertEqual(w.fit, "page")
        self.assertAlmostEqual(w.scale * 1300, w.view.viewport().height(), delta=1)
        self.assertEqual(w.level.currentText(), f"{w.scale * 75:.1f}%")
        w._set_zoom(0)
        self.assertAlmostEqual(w.scale, 96 / 72)
        self.assertEqual(w.level.currentText(), "100%")
        w.zoom_in.trigger()
        self.assertEqual(w.level.currentText(), "115%")
        w.zoom_out.trigger()
        self.assertAlmostEqual(w.scale, 96 / 72)
        w._set_zoom(w.level.findText("400%"))
        self.assertAlmostEqual(w.scale, 4 * 96 / 72)
        w._set_default("page")
        one = w.scale
        w.go(1)
        w.double_action.trigger()
        self.assertAlmostEqual(w.scale, one)
        self.assertEqual(w.current, 1)
        w._set_default("width")
        self.assertEqual(w.fit, "width")
        self.assertLessEqual(w.scale * (w.rects[0] | w.rects[1]).width(), w.view.viewport().width() + 1)

    def test_classic_night_preserves_colors_and_preview(self):
        color = self.base / "色块.pdf"
        from pypdf.generic import DecodedStreamObject
        with PdfWriter() as writer:
            page = writer.add_blank_page(300, 400)
            stream = DecodedStreamObject()
            stream.set_data(b"1 0.8 0.4 rg 0 0 300 400 re f")
            page.replace_contents(stream)
            writer.write(color)
        w = self.classic_reader(color)
        w.side_buttons["预览"].click()
        QTest.qWait(180)
        preview = w.thumbs.item(0).icon().cacheKey()
        self.assertTrue(preview)
        self.assertEqual([a.text() for a in w.tone_button.menu().actions()],
                         ["默认经典", "绿色护眼", "夜间模式", "羊皮纸"])
        def center():
            image = w.view.viewport().grab().toImage()
            return image.pixelColor(image.rect().center()).getRgb()[:3]
        normal = center()
        self.assertEqual(normal, (255, 204, 102))
        w.tones["夜间"].trigger()
        QTest.qWait(80)
        for before, after in zip(normal, center()):
            self.assertAlmostEqual(after, before * 0.59, delta=2)
        self.assertAlmostEqual(w.view.viewport().grab().toImage().pixelColor(3, 10).red(), 139, delta=2)
        self.assertEqual(preview, w.thumbs.item(0).icon().cacheKey())
        self.assertEqual(pdf.render_page(w.doc, 0, 1).pixelColor(20, 20).getRgb()[:3], normal)
        w.tones["默认"].trigger()
        QTest.qWait(80)
        self.assertEqual(center(), normal)

    def test_classic_print_menu_routes_without_submission(self):
        with patch.object(pdf.PdfWindow, "print_doc") as direct, \
                patch.object(pdf.PdfWindow, "batch_print") as batch:
            w = self.classic_reader()
            self.assertIs(w.print_button.menu(), w.print_menu)
            self.assertTrue(w.print_button.isVisible())
            self.assertEqual([a.text() for a in w.print_menu.actions()], ["打印", "发票打印", "批量打印"])
            regular, invoice, multiple = w.print_menu.actions()
            regular.trigger()
            direct.assert_called_once_with()
            batch.assert_not_called()
            invoice.trigger()
            batch.assert_called_once_with(True)
            multiple.trigger()
            self.assertEqual(batch.call_count, 2)
            batch.assert_called_with()

    def test_annotation_save_backup_readback_repeated_and_changed_key(self):
        self.w.go(1)
        self.w.toggle_mark()
        self.w._add_note(self.area, "高亮")
        self.assertTrue(self.host.tabs.tabText(0).startswith("* "))
        prior = self.w.key
        with patch.object(QMessageBox, "question", return_value=QMessageBox.Yes):
            self.assertTrue(self.w.save_original())
        self.assertFalse(self.w.pending_annotations)
        self.assertNotEqual(self.w.key, prior)
        self.assertEqual(self.path.with_name(self.path.name + ".original.bak").read_bytes(), self.original)
        self.assertFalse(self.host.tabs.tabText(0).startswith("* "))
        first_change = self.path.read_bytes()
        self.assertNotEqual(first_change, self.original)
        self.assertEqual(len(self.w.embedded), 1)
        self.w.annotations.setCurrentRow(0)
        with patch.object(pdf.QInputDialog, "getMultiLineText", return_value=("评论", True)):
            self.w._edit_item(self.w.annotations)
        with patch.object(QMessageBox, "question", return_value=QMessageBox.Yes):
            self.assertTrue(self.w.save_original())
        self.assertEqual((self.base / "批注文档.pdf.original.1.bak").read_bytes(), first_change)
        self.host.close_tab(0)
        with PdfReader(self.path) as reader:
            notes = reader.pages[0].annotations
            self.assertEqual(len(notes), 1)
            self.assertEqual(notes[0].get_object()["/Contents"], "评论")
        reopened = pdf.PdfWindow(str(self.path))
        self.assertEqual(len(reopened.rows), 1)
        self.assertEqual(reopened.bookmarks, {1: "第 2 页"})
        self.assertEqual(len(reopened.notes), 0)
        reopened.close()
        self.warning.assert_not_called()

    def test_writeback_cancel_and_external_change(self):
        self.w._add_note(self.area, "高亮")
        with patch.object(QMessageBox, "question", return_value=QMessageBox.No):
            self.assertFalse(self.w.save_original())
        self.assertFalse(list(self.base.glob("*.bak")))
        self.w.source_stamp = (-1, -1, -1, -1)
        with patch.object(QMessageBox, "question") as confirm:
            self.assertFalse(self.w.save_original())
            confirm.assert_not_called()
        self.warning.assert_called_once()
        self.assertIn("修改", self.warning.call_args[0][-1])
        self.assertEqual(self.path.read_bytes(), self.original)
        self.assertTrue(self.w.pending_annotations)

    def test_invalid_candidate_or_failed_rename_keeps_source(self):
        self.w._add_note(self.area, "高亮")
        def bad_output(source, path, *_args, **_kwargs):
            path.write_bytes(source.read_bytes())
        with self.assertRaisesRegex(ValueError, "回读"):
            pdfsave.replace(self.w, bad_output)
        self.assertFalse(list(self.base.glob("*.bak")))
        with patch.object(pdfsave.os, "replace", side_effect=PermissionError("只读")), \
             patch.object(QMessageBox, "question", return_value=QMessageBox.Yes):
            self.assertFalse(self.w.save_original())
        self.assertEqual(self.path.read_bytes(), self.original)
        self.assertTrue(self.w.pending_annotations)
        self.assertEqual(len(self.w.notes), 1)
        self.assertIn("Sample 1", self.w._page_text(0))
        self.assertFalse(list(self.base.glob("千千看图-批注-*")))
        self.assertIn("只读", self.warning.call_args[0][-1])

    def test_block_form_and_pdf_compatible_ai(self):
        form = self.base / "form.pdf"
        with PdfWriter() as writer:
            writer.add_blank_page(300, 300)
            writer.root_object[NameObject("/AcroForm")] = DictionaryObject()
            writer.write(form)
        with self.assertRaisesRegex(ValueError, "表单"):
            pdfsave.check(form, pdfsave.stamp(form))
        ai = self.base / "picture.ai"
        ai.write_bytes(self.original)
        drawing = self.host.open_path(ai)
        drawing._add_note(drawing.rects[0].adjusted(10, 10, -140, -150), "下划线")
        with patch.object(QMessageBox, "question") as confirm:
            self.assertFalse(drawing.save_original())
            confirm.assert_not_called()
        self.assertEqual(ai.read_bytes(), self.original)
        self.assertIn("仅支持另存", self.warning.call_args[0][-1])

    def test_confirm_close_choices_and_no_partial_close(self):
        self.w._add_note(self.area, "高亮")
        self.host.open_path(self.other)
        self.w.ask_close.trigger()
        self.assertFalse(self.host.tabs.currentWidget().ask_close.isChecked())
        with patch.object(QMessageBox, "question") as multi, \
             patch.object(QMessageBox, "exec", return_value=0):
            self.assertFalse(self.host.close())
            multi.assert_not_called()
        self.assertEqual(self.host.tabs.count(), 2)
        self.assertFalse(self.host.tabs.currentWidget().ask_close.isChecked())
        def clicked(dialog):
            return next(b for b in dialog.buttons() if b.text() == "另存为…")
        with patch.object(QMessageBox, "exec", return_value=0), \
             patch.object(QMessageBox, "clickedButton", clicked), \
             patch.object(self.w, "_target", return_value=None):
            self.assertFalse(self.host.close_tab(0))
        self.assertEqual(self.host.tabs.count(), 2)
        target = self.base / "保存.pdf"
        with patch.object(QMessageBox, "exec", return_value=0), \
             patch.object(QMessageBox, "clickedButton", clicked), \
             patch.object(self.w, "_target", return_value=target):
            self.assertTrue(self.host.close_tab(0))
        self.assertEqual(self.host.tabs.count(), 1)
        with PdfReader(target) as saved:
            self.assertEqual(len(saved.pages[0].annotations), 1)
        self.assertEqual(self.path.read_bytes(), self.original)

    def test_ofd_direct_conversion_and_no_overwrite(self):
        from test_ofd import fixture as ofd_fixture
        src = self.base / "发票.ofd"
        with ZipFile(src, "x") as package:
            for name, data in ofd_fixture().items():
                package.writestr(name, data)
        w = self.host.open_path(src)
        target = self.base / "转出.pdf"
        original = src.read_bytes()
        actions = {a.text(): a for a in w.actions()}
        self.assertFalse(actions["将批注写回原 PDF 并备份…"].isEnabled())
        with patch.object(w, "_target", return_value=target):
            actions["转为 PDF"].trigger()
        self.host.close_tab(1)
        self.assertEqual(src.read_bytes(), original)
        with PdfReader(target) as saved:
            self.assertEqual(len(saved.pages), 2)
            self.assertEqual(saved.metadata.creator, "千千看图")

    def test_word_finished_dialog_does_not_launch_without_action(self):
        dest = self.base / "converted.docx"
        def clicked(dialog):
            return next(b for b in dialog.buttons() if b.text() == "打开所在目录")
        with patch.object(pdf.QInputDialog, "getItem", return_value=("可编辑文字", True)), \
             patch.object(self.w, "_ask_pages", return_value=[0]), \
             patch.object(self.w, "_target", return_value=dest), \
             patch.object(QMessageBox, "exec", return_value=0), \
             patch.object(pdf.QDesktopServices, "openUrl", return_value=True) as launch:
            self.w.save_word()
            self.assertTrue(dest.is_file())
            launch.assert_not_called()
            with patch.object(QMessageBox, "clickedButton", clicked), \
                 patch.object(self.w, "_target", return_value=dest.with_name("local.docx")):
                self.w.save_word()
            launch.assert_called_once()
            self.assertEqual(Path(launch.call_args[0][0].toLocalFile()), self.base)
        self.warning.assert_not_called()


if __name__ == "__main__":
    unittest.main()


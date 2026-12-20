"""Tiny synthetic, local-only fixtures. No printer, network or original photos."""
import io
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PIL import Image
from pypdf import PdfReader
from PySide6.QtCore import QEventLoop, QPoint, Qt, QTimer
from PySide6.QtGui import QWheelEvent
from PySide6.QtTest import QTest
from PySide6.QtPrintSupport import QPrinter
from PySide6.QtWidgets import QApplication, QMessageBox
import batch


class BatchTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.a, self.b = self.root / "红色10.png", self.root / "红色2.png"
        Image.new("RGB", (48, 24), "red").save(self.a)
        Image.new("RGBA", (24, 48), "blue").save(self.b)
        self.paths = [self.a, self.b]

    def test_rename_rules(self):
        plan = batch.rename_plan(self.paths, "T_*_#", 7, 2, 2, "红色", "图", 1, 2)
        self.assertEqual([p.name for p in plan.values()], ["t_图10_07.PNG", "t_图2_09.PNG"])
        plan = batch.rename_plan(self.paths, "A_#", start=26, sequence=1, new_extension=".jpg")
        self.assertEqual([p.name for p in plan.values()], ["A_Z.jpg", "A_AA.jpg"])
        plan = batch.rename_plan(self.paths, "*", insertion="图", position=2, delete=1)
        self.assertEqual(plan[self.a].name, "红图10.png")
        with self.assertRaises(ValueError):
            batch.rename_plan([], "*")
        for bad in ("", "CON", "aux", "dir/file", "D:\\here", "abc. ", ".."):
            with self.assertRaises(ValueError):
                batch.rename_plan(self.paths, bad)
        p = self.root / "同名.png"
        p.write_bytes(b"unrelated")
        with self.assertRaises(FileExistsError):
            batch.rename_files(batch.rename_plan(self.paths, "同名"))
        plan = batch.rename_plan(self.paths, "同名", resolve=True)
        batch.verify_plan(plan)
        self.assertEqual({p.name for p in plan.values()}, {"同名 (2).png", "同名 (3).png"})
        self.assertEqual(p.read_bytes(), b"unrelated")

    def test_one_click_delete_first_character_from_camera_name(self):
        f = self.root / "2-转向.jpg"
        f.write_bytes(self.a.read_bytes())
        d = batch.BatchDialog([f], mode="rename")
        self.addCleanup(d.close)
        self.assertEqual(d.table.item(0, 1).text(), f.name)
        self.assertEqual((d.position.value(), d.delete_at.value(), d.delete_count.value()), (1, 1, 1))
        d.delete_enabled.click()
        self.assertEqual(d.table.item(0, 1).text(), "-转向.jpg")
        batch.rename_files(d._plan())
        self.assertFalse(f.exists())
        self.assertEqual((self.root/"-转向.jpg").read_bytes(), self.a.read_bytes())

    def test_rename_toggles_restore_values_and_sort_preview(self):
        d = batch.BatchDialog(self.paths, mode="rename")
        self.addCleanup(d.close)
        self.assertFalse(d.insert.isEnabled() or d.delete_count.isEnabled() or d.new_extension.isEnabled())
        d.override_ext.click()
        d.new_extension.setText("jpg")
        d.insert_enabled.click()
        d.position.setValue(0)
        d.insert.setText("_新")
        d.delete_enabled.click()
        d.delete_at.setValue(1)
        d.delete_count.setValue(1)
        self.assertEqual(d.table.item(0, 1).text(), "色10_新.jpg")
        for ctrl in (d.override_ext, d.insert_enabled, d.delete_enabled):
            ctrl.click()
        self.assertEqual(d.table.item(0, 1).text(), self.a.name)
        self.assertFalse(d.submit.isEnabled())
        d.insert_enabled.click()
        d.table.horizontalHeader().sectionClicked.emit(0)
        self.assertEqual(d.table.item(0, 1).text(), "红色2_新.png")
        self.assertEqual(d.new_extension.text(), "jpg")

    def _classic_conversion(self, paths):
        host = batch.QWidget()
        host.config = {"classic": True}
        self.addCleanup(host.close)
        d = batch.BatchDialog(paths, host, "convert")
        self.addCleanup(d.close)
        return d

    def test_classic_conversion_single_image_initial_size_and_list_switch(self):
        Image.new("RGB", (800, 470)).save(self.a)
        with patch.object(batch, "open_image", wraps=batch.open_image) as opened:
            d = self._classic_conversion([self.a])
            self.assertTrue(d.thumbnails.isChecked())
            d._load_thumbnails()
            d._load_thumbnails()
            self.assertEqual(opened.call_count, 1)
        self.assertFalse(d.table.item(0, 0).icon().isNull())
        self.assertTrue(d.table.isColumnHidden(1))
        self.assertTrue(d.percent_radio.isChecked() and d.preserve_animation.isChecked())
        self.assertEqual((d.percent.value(), d.format.currentText()), (100, batch.ORIGINAL))
        self.assertEqual((d.width_px.value(), d.height_px.value()), (800, 470))
        d.thumbnails.click()
        self.assertTrue(d.table.item(0, 0).icon().isNull())
        self.assertFalse(d.table.isColumnHidden(1))
        d.pixels_radio.click()
        d.lock_ratio.setChecked(True)
        d.width_px.setValue(400)
        self.assertEqual(d.height_px.value(), 235)
        d.presets_radio.click()
        self.assertIn("缩略图", d.preset.currentText())
        self.assertEqual(batch.transform(self.a, d._options()).size, (100, 58))
        d.pixels_radio.click()
        d.thumbnails.click()
        d._load_thumbnails()
        self.assertEqual(batch.transform(self.a, d._options()).size, (400, 235))

    def test_classic_thumbnail_preset_applies_per_file_after_orientation(self):
        Image.new("RGB", (800, 470)).save(self.a)
        photo = self._orient_photo()
        d = self._classic_conversion([photo])
        d._load_thumbnails()
        self.assertEqual((d.width_px.value(), d.height_px.value()), (12, 24))
        d.presets_radio.click()
        d._add([self.a])
        opts = d._options()
        for source, size in ((self.a, (100, 58)), (photo, (50, 100))):
            target = batch.convert_one(source, opts, self.root)
            with Image.open(target) as result:
                self.assertEqual(result.size, size)
        d.preset.setCurrentText("640 × 480")
        self.assertEqual((d.width_px.value(), d.height_px.value()), (640, 480))
        d.percent_radio.click()
        self.assertEqual(batch.transform(self.a, d._options()).size, (800, 470))

    def test_classic_multiple_selection_stays_lazy_and_preserves_user_dimensions(self):
        with patch.object(batch, "open_image") as opened:
            d = self._classic_conversion(self.paths)
            self.assertFalse(d.thumbnails.isChecked())
            d._load_thumbnails()
            opened.assert_not_called()
        d.pixels_radio.click()
        d.width_px.setValue(253)
        d.height_px.setValue(144)
        d._clear()
        d._add([self.a])
        d.thumbnails.click()
        d._load_thumbnails()
        self.assertEqual(batch.transform(self.a, d._options()).size, (253, 144))

    def test_conversion_radios_and_thumbnails(self):
        d = batch.BatchDialog(self.paths)
        self.addCleanup(d.close)
        self.assertTrue(d.percent_radio.isChecked())
        d.pixels_radio.click()
        d.width_px.setValue(37)
        d.height_px.setValue(51)
        self.assertEqual(batch.transform(self.a, d._options()).size, (37, 51))
        d.presets_radio.click()
        self.assertTrue(d.presets_radio.isChecked())
        self.assertEqual((d.width_px.value(), d.height_px.value()), (640, 480))
        d.percent_radio.click()
        d.percent.setValue(50)
        self.assertEqual(batch.transform(self.a, d._options()).size, (24, 12))
        d.thumbnails.click()
        d._load_thumbnails()
        self.assertFalse(d.table.item(0, 0).icon().isNull())
        self.assertTrue(d.table.isColumnHidden(1))
        d.action.setCurrentIndex(d._modes.index("rename"))
        self.assertFalse(d.table.isColumnHidden(1))
        self.assertTrue(d.table.item(0, 0).icon().isNull())

    def test_text_stamp_transparency_and_empty_guard(self):
        d = batch.BatchDialog(self.paths, mode="text")
        self.addCleanup(d.close)
        self.assertEqual(d.submit.text(), "开始添加文字")
        with self.assertRaisesRegex(ValueError, "请输入水印文字"):
            d._options()
        d.mark.setText("样本")
        d.alpha_slider.setValue(85)
        d.anchor_grid.button(8).click()
        self.assertEqual(d.opacity.value(), 15)
        self.assertEqual(d.anchor.currentIndex(), 8)

    def _proof(self, paths, rows=1):
        d = batch.BatchDialog(paths, mode="print")
        self.addCleanup(d.close)
        d.resize(980, 720)
        d.print_color.setCurrentIndex(0)
        d.print_rows.setValue(rows)
        d.show()
        self.app.processEvents()
        d._paint_proof()
        self.assertTrue(d.proof.cells, d.proof.text())
        return d

    def _wheel(self, proof, index=0, delta=-120, modifier=Qt.NoModifier):
        pt = proof.transform.map(proof.cells[index].clip.center()).toPoint()
        event = QWheelEvent(pt, proof.mapToGlobal(pt), QPoint(), QPoint(0, delta),
                            Qt.NoButton, modifier, Qt.NoScrollPhase, False)
        self.app.sendEvent(proof, event)
        self.assertTrue(event.isAccepted())

    def test_print_direct_drag_keys_center_and_cancel(self):
        d = self._proof(self.paths, 2)
        p = d.proof
        pt = p.transform.map(p.cells[0].bounds.center()).toPoint()
        delta = QPoint(15, -16)
        QTest.mousePress(p, Qt.LeftButton, Qt.NoModifier, pt)
        QTest.mouseMove(p, pt + delta)
        self.assertFalse(p.grab().isNull())
        self.assertEqual(d._target_path(), self.a)
        self.assertEqual(d.proof_files.currentRow(), 0)
        QTest.keyClick(p, Qt.Key_Escape)
        QTest.mouseRelease(p, Qt.LeftButton, Qt.NoModifier, pt + delta)
        self.assertTrue(d.isVisible())
        self.assertFalse(d.print_rules)
        clip = p.transform.mapRect(p.cells[0].clip)
        QTest.mousePress(p, Qt.LeftButton, Qt.NoModifier, pt)
        QTest.mouseRelease(p, Qt.LeftButton, Qt.NoModifier, pt + delta)
        self.assertEqual(d.shift_x.value(), round(1500 / clip.width()))
        self.assertEqual(d.shift_y.value(), round(-1600 / clip.height()))
        self.assertNotIn(self.b, d.print_rules)
        offset = d.shift_x.value()
        QTest.keyClick(p, Qt.Key_Left)
        self.assertEqual(d.shift_x.value(), offset - 1)
        d.proof_tools[2].click()
        self.assertEqual((d.shift_x.value(), d.shift_y.value()), (0, 0))
        d.reset_placement.click()
        self.assertIsNone(d.print_rules[self.a].placement)

    def test_print_preview_resize_scroll_and_rotation(self):
        d = self._proof(self.paths, 2)
        p = d.proof
        src = p.cells[1]
        handle = p._handle(src).center().toPoint()
        QTest.mousePress(p, Qt.LeftButton, Qt.NoModifier, handle)
        QTest.mouseRelease(p, Qt.LeftButton, Qt.NoModifier, handle-QPoint(12, 24))
        self.assertEqual(d._target_path(), self.b)
        w, h = d.print_width.value(), d.print_height.value()
        self.assertLess(w, src.bounds.width())
        self.assertAlmostEqual(2*w, h, delta=1)
        self.assertAlmostEqual(src.bounds.x(), p.cells[1].bounds.x(), delta=src.clip.width()*.0051)
        self.assertAlmostEqual(src.bounds.y(), p.cells[1].bounds.y(), delta=src.clip.height()*.0051)
        self._wheel(p, 1, 120, Qt.ControlModifier)
        self.assertEqual((d.print_angle.value(),d.print_width.value(),d.print_height.value()), (90, h, w))
        d.proof_tools[0].click()
        self.assertEqual(d.print_angle.value(), 0)
        self._wheel(p, 1)
        self.assertEqual((d.print_width.value(),d.print_height.value()), (round(w/1.1),round(h/1.1)))
        self.assertEqual(d._print_layout(), batch.PrintLayout())
        self.assertNotIn(self.a, d.print_rules)

    def test_print_click_after_page_change_does_not_edit_stale_file(self):
        d = self._proof(self.paths)
        p = d.proof
        pt = p.transform.map(p.cells[0].bounds.center()).toPoint()
        QTest.mousePress(p, Qt.LeftButton, Qt.NoModifier, pt)
        d.proof_page.setValue(2)
        self.assertFalse(p.cells)
        QTest.mouseRelease(p, Qt.LeftButton, Qt.NoModifier, pt - QPoint(30, 30))
        self.assertFalse(d.print_rules)
        d._paint_proof()
        self.assertEqual(p.cells[0].path, self.b)
        self._wheel(p)
        self.assertEqual(d._target_path(), self.b)
        d.proof_files.setCurrentRow(0)
        self.assertEqual((d.proof_page.value(), d._target_path()), (1, self.a))
        d._clear()
        self.assertFalse(p.cells)
        self.assertEqual(d.proof_files.count(), 0)

    def test_print_document_override_has_own_angle_and_keeps_later_page(self):
        doc = self._print_doc()
        d = self._proof([self.a, doc, self.b])
        d.proof_page.setValue(3)
        d._paint_proof()
        self.assertEqual(d.proof.cells[0].path, doc)
        self._wheel(d.proof, delta=120, modifier=Qt.ControlModifier)
        self.assertEqual(d.proof_page.value(), 3)
        self.assertEqual(d.print_rules[doc].placement.rotation, 90)
        self.assertEqual(d.proof.cells[0].angle, 90)
        d.shift_x.setValue(5)
        self.assertEqual(d.proof_page.value(), 3)
        d.proof_page.setValue(2)
        d._paint_proof()
        self.assertEqual(d.proof.cells[0].angle, 90)
        self.assertEqual(d.proof.cells[0].layout.shift_x, 5)
        d.proof_page.setValue(4)
        d._paint_proof()
        self.assertEqual(d.proof.cells[0].angle, 0)
        self.assertEqual(d.proof.cells[0].layout.shift_x, 0)
        self.assertEqual(d._print_layout(), batch.PrintLayout())

    def test_print_selection_offsets_with_margins_and_column_first(self):
        d = self._proof(self.paths, 2)
        d.print_cols.setValue(2)
        d.print_flow.setCurrentIndex(1)
        d.print_labels.setChecked(True)
        d.print_gap.setValue(15)
        d.print_direction.setCurrentIndex(1)
        d._paint_proof()
        p = d.proof
        first, second = p.cells
        self.assertEqual(first.clip.left(), second.clip.left())
        self.assertGreater(second.clip.top(), first.clip.bottom())
        self.assertIsNone(p.hit(p.transform.map(first.clip.center() +
                                                (second.clip.center()-first.clip.center())/2)))
        corner = p.transform.map(first.clip.topLeft()).toPoint()-QPoint(1,1)
        self.assertIsNone(p.hit(corner))
        QTest.mouseClick(p, Qt.LeftButton, Qt.NoModifier, p.transform.map(second.bounds.center()).toPoint())
        self.assertEqual(d._target_path(), self.b)
        self.assertFalse(d.print_rules)

    def test_individual_print_position_size_rotation_proof_and_pdf_agree(self):
        import pypdfium2 as pdfium
        from contextlib import closing
        # A two-colour image lets the probe distinguish a rotation from a simple resize.
        image = Image.new("RGB", (48, 24), "red")
        image.paste("#00ff00", (24, 0, 48, 24))
        image.save(self.a)
        d = batch.BatchDialog(self.paths, mode="print")
        self.addCleanup(d.close)
        d.print_color.setCurrentIndex(0)
        d.print_cols.setValue(2)
        d.print_gap.setValue(0)
        printer = QPrinter()
        printer.setOutputFormat(QPrinter.PdfFormat)
        output = self.root / "逐图.pdf"
        printer.setOutputFileName(str(output))
        printer.setResolution(72)
        original = d._render_pages(printer, proof_page=1)
        self.assertFalse(output.exists())
        d.print_target.setCurrentIndex(1)
        d.print_angle.setValue(90)
        d.print_scale.setCurrentIndex(3)
        d.print_width.setValue(70)
        d.print_height.setValue(120)
        d.shift_x.setValue(20)
        d.shift_y.setValue(-20)
        proof = d._render_pages(printer, proof_page=1)
        w, h = proof.width(), proof.height()
        self.assertEqual(original.copy(w//2+1, 0, w//2-1, h), proof.copy(w//2+1, 0, w//2-1, h))
        margin = printer.pageLayout().paintRectPixels(72)
        x = round(margin.x() + 0.35*margin.width())
        y = round(margin.y() + 0.30*margin.height())
        marks = {(x, y-25): "#ff0000", (x, y+25): "#00ff00", (x-40, y): "#ffffff",
                 (x, y-65): "#ffffff", (3*w//4, h//2): "#0000ff"}
        for point, color in marks.items():
            self.assertEqual(proof.pixelColor(*point).name(), color)
        self.assertFalse(output.exists())
        d._render_pages(printer)
        with closing(pdfium.PdfDocument(output)) as doc, closing(doc[0]) as page:
            self.assertEqual(len(doc), 1)
            with closing(page.render(scale=1)) as bitmap:
                pixels = bitmap.to_pil().convert("RGB")
        for point, color in marks.items():
            # Qt's PDF backend re-encodes RGB, so allow small colour quantisation.
            observed = pixels.getpixel(point)
            expected = batch.QColor(color).getRgb()[:3]
            self.assertLessEqual(max(abs(a-b) for a, b in zip(observed, expected)), 4, (point, observed))

    def test_individual_print_rules_follow_paths_and_clear_removed_images(self):
        duplicate = self.root / "子目录" / self.a.name
        duplicate.parent.mkdir()
        duplicate.write_bytes(self.b.read_bytes())
        d = batch.BatchDialog([self.a, duplicate, self.b], mode="print")
        self.addCleanup(d.close)
        d.print_angle.setValue(10)
        d.print_target.setCurrentIndex(1)
        self.assertFalse(d.print_rules)
        d.print_angle.setValue(-30)
        d.shift_x.setValue(8)
        d.print_scale.setCurrentIndex(2)
        d.print_percent.setValue(100)
        d._set_print_rules([self.a], copies=2)
        self.assertEqual(d.print_rules[self.a].copies, 2)
        self.assertEqual(d.print_rules[self.a].placement.rotation, 330)
        d.print_target.setCurrentIndex(2)
        self.assertEqual(d.proof_page.value(), 3)
        self.assertEqual((d.print_angle.value(), d.shift_x.value()), (10, 0))
        d.shift_y.setValue(-12)
        d.table.selectRow(1)
        d._move_row(-1)
        self.assertEqual(d.print_target.currentIndex(), 1)
        self.assertEqual(d._target_path(), duplicate)
        self.assertEqual(d.proof_page.value(), 1)
        d._sort()
        self.assertEqual(d._target_path(), duplicate)
        self.assertEqual(d.shift_y.value(), -12)
        d.print_target.setCurrentIndex(d.print_target.findData(str(self.a)))
        self.assertEqual((d.print_angle.value(), d.shift_x.value(), d.print_scale.currentIndex()), (-30, 8, 2))
        d.table.selectRow(d._paths.index(self.a))
        d._remove()
        self.assertIsNone(d._target_path())
        self.assertEqual(d.print_angle.value(), 10)
        d._add([self.a])
        self.assertNotIn(self.a, d.print_rules)
        self.assertEqual(d.print_rules[duplicate].placement.shift_y, -12)
        d.print_target.setCurrentIndex(d.print_target.findData(str(self.a)))
        self.assertEqual(d.print_angle.value(), 10)

    def test_individual_rotation_has_white_corners_and_list_reselection(self):
        d = batch.BatchDialog(self.paths, mode="print")
        self.addCleanup(d.close)
        d.print_target.setCurrentIndex(1)
        d.print_angle.setValue(45)
        device = QPrinter()
        device.setOutputFormat(QPrinter.PdfFormat)
        d._apply_print_options(device)
        proof = d._render_pages(device, proof_page=1)
        self.assertEqual(proof.pixelColor(proof.width()//8, proof.height()//4).name(), "#ffffff")
        self.assertLess(proof.pixelColor(proof.width()//2, proof.height()//2).red(), 150)
        d.table.cellClicked.emit(1, 0)
        self.assertEqual((d._target_path(), d.print_angle.value()), (self.b, 0))
        d.table.cellClicked.emit(0, 0)
        self.assertEqual((d._target_path(), d.print_angle.value()), (self.a, 45))

    def test_individual_reset_and_apply_all_preserve_ranges(self):
        doc = self._print_doc()
        d = batch.BatchDialog([doc, *self.paths], mode="print")
        self.addCleanup(d.close)
        d._set_print_rules([doc], "2", copies=3)
        d.print_target.setCurrentIndex(1)
        self.assertEqual(d._target_path(), self.a)
        self.assertEqual(d.proof_page.value(), 4)
        d.print_angle.setValue(90)
        d.reset_placement.click()
        self.assertEqual(d.print_angle.value(), 0)
        d.print_target.setCurrentIndex(2)
        d.print_fit.setChecked(True)
        d.shift_x.setValue(-10)
        d._set_print_rules([self.b], copies=2)
        d.copy_placement.click()
        self.assertIsNone(d._target_path())
        self.assertTrue(d._print_layout().fill)
        self.assertEqual(d._print_layout().shift_x, -10)
        self.assertEqual(d.print_rules[doc], batch.PrintRule("2", 3))
        self.assertEqual(d.print_rules[self.b], batch.PrintRule("", 2))
        self.assertFalse(d.copy_placement.isEnabled())

    def test_printer_selection_and_missing_device_never_prints(self):
        d = batch.BatchDialog(self.paths, mode="print")
        self.addCleanup(d.close)
        with patch.object(batch, "QPrinterInfo") as info, patch.object(batch, "QInputDialog") as pick, \
                patch.object(batch, "QPrinter"), patch.object(batch, "QPrintPreviewDialog") as final:
            info.availablePrinterNames.return_value = ["测试设备"]
            pick.getItem.return_value = ("测试设备", True)
            d.printer_button.click()
            self.assertEqual(d.printer_name, "测试设备")
            info.availablePrinterNames.return_value = []
            with self.assertRaisesRegex(ValueError, "不可用"):
                d._print()
            final.assert_not_called()

    def test_proof_pages_color_transform_and_no_file(self):
        d = batch.BatchDialog(self.paths, mode="print")
        self.addCleanup(d.close)
        self.assertEqual(d.print_color.currentIndex(), 1)
        self.assertEqual(d.proof_page.maximum(), 2)
        d.print_color.setCurrentIndex(0)
        d.print_angle.setValue(-45)
        self.assertEqual(d._print_layout().rotation, 315)
        d.print_rotate.setCurrentIndex(1)
        self.assertEqual(d.angle_slider.value(), 90)
        d.print_scale.setCurrentIndex(3)
        d.print_width.setValue(300)
        d.print_height.setValue(400)
        d.shift_x.setValue(25)
        printer = QPrinter()
        printer.setOutputFormat(QPrinter.PdfFormat)
        destination = self.root / "不会生成.pdf"
        printer.setOutputFileName(str(destination))
        d._apply_print_options(printer)
        for index, rgb in enumerate(("#ff0000", "#0000ff"), 1):
            proof = batch.print_pages(printer, self.paths, layout=d._print_layout(), proof_page=index)
            self.assertEqual(proof.pixelColor(proof.width()//2, proof.height()//2).name(), "#ffffff")
            self.assertEqual(proof.pixelColor(3*proof.width()//4, proof.height()//2).name(), rgb)
        with self.assertRaisesRegex(ValueError, "没有内容"):
            batch.print_pages(printer, self.paths, proof_page=3)
        self.assertFalse(destination.exists())
        d.print_scale.setCurrentIndex(0)
        d.print_angle.setValue(30)
        d.shift_x.setValue(0)
        d._paint_proof()
        self.assertFalse(d.proof.pixmap().isNull(), d.proof.text())
        d._print_preset(1, 2)
        self.assertEqual(d.proof_page.maximum(), 1)
        d.proof_toggle.click()
        self.assertEqual(d.file_panel.currentWidget(), d.table)

    def test_rename_swap_and_rollback(self):
        before = [p.read_bytes() for p in self.paths]
        plan = {self.a:self.b, self.b:self.a}
        move = batch._move
        moves = 0
        def fail_once(src, dest):
            nonlocal moves
            moves += 1
            if moves == 4:
                raise PermissionError("locked")
            move(src, dest)
        with patch.object(batch, "_move", fail_once), self.assertRaisesRegex(RuntimeError, "回滚"):
            batch.rename_files(plan)
        self.assertEqual([p.read_bytes() for p in self.paths], before)
        self.assertFalse(list(self.root.glob("*.tmp")))
        log = batch.rename_files(plan)
        self.assertIn(self.a.name, log.read_text(encoding="utf8"))
        self.assertEqual([p.read_bytes() for p in self.paths], before[::-1])

    def test_rename_original_preview_letters_steps_and_row_order(self):
        d = batch.BatchDialog(self.paths, mode="rename")
        self.addCleanup(d.close)
        self.assertEqual(d.content.direction(), batch.QBoxLayout.RightToLeft)
        self.assertEqual(d.table.columnCount(), 3)
        self.assertEqual([d.table.horizontalHeaderItem(i).text() for i in range(3)],
                         ["原文件名", "预览", "结果"])
        self.assertEqual((d.template.text(), d.start.value(), d.step.value(), d.digits.value()),
                         ("", 1, 1, 1))
        self.assertTrue(d.pad.isChecked())
        self.assertFalse(d.letters.isChecked() or d.resolve.isChecked())
        self.assertFalse(d.submit.isEnabled())
        self.assertEqual(d.table.item(1, 1).text(), self.b.name)
        d.template.setText("A_#_*")
        self.assertEqual(d.table.item(0, 1).text(), "A_1_红色10.png")
        d.start.setValue(25)
        d.step.setValue(3)
        d.digits.setValue(4)
        self.assertEqual(d.table.item(1, 1).text(), "A_0028_红色2.png")
        d.letters.click()
        self.assertEqual(d.table.item(1, 1).text(), "A_ab_红色2.png")
        d.sequence.setCurrentIndex(1)
        self.assertEqual(d.table.item(0, 1).text(), "A_Y_红色10.png")
        d.letters.click()
        self.assertEqual(d.table.item(0, 1).text(), "A_0025_红色10.png")
        d.table.setCurrentCell(1, 0)
        d.move_first.click()
        self.assertEqual(d._paths, [self.b, self.a])
        self.assertEqual(d.table.item(0, 1).text(), "A_0025_红色2.png")
        d.move_last.click()
        self.assertEqual(d._paths, self.paths)
        with patch.object(QMessageBox, "question", return_value=QMessageBox.No):
            d._rename()
        self.assertTrue(self.a.exists() and self.b.exists())
        self.assertEqual(len(list(self.root.iterdir())), 2)

    def test_rename_ui_undo(self):
        d = batch.BatchDialog(list(map(str,self.paths)), mode="rename")
        d.digits.setValue(3)
        d.template.setText("p-#")
        with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes):
            d._rename()
            self.assertEqual(d.renamed[str(self.b)], str(self.root / "p-002.png"))
            self.assertEqual([d.table.item(1, col).text() for col in range(3)],
                             [self.b.name, "p-002.png", "成功"])
            self.assertFalse(d.submit.isEnabled())
            d.template.setText("q-#")
            self.assertEqual(d.table.item(1, 0).text(), "p-002.png")
            self.assertTrue(d.submit.isEnabled())
            d._rename()
            self.assertEqual(d.renamed[str(self.b)], str(self.root / "q-002.png"))
        d._undo_rename()
        self.assertTrue((self.root / "p-002.png").is_file())
        self.assertEqual(d.table.item(1, 2).text(), "已撤销")
        d._undo_rename()
        self.assertFalse(d.renamed)
        self.assertTrue(self.a.is_file() and self.b.is_file())
        d.close()

    def test_transform_first_frame_and_orientation(self):
        pic = self.root / "方向.jpg"
        exif = Image.Exif()
        exif[274] = 6
        Image.new("RGB", (20, 30)).save(pic, exif=exif)
        self.assertEqual(batch.transform(pic, batch.Convert()).size, (30, 20))
        img = batch.transform(self.a, batch.Convert(size_mode=2, width=20, clockwise=90))
        self.assertEqual(img.size, (20, 40))
        img = batch.transform(self.a, batch.Convert(logo=str(self.b), mark_width=30, anchor=4))
        self.assertGreater(img.getpixel((24,12))[2], 80)
        txt = batch.transform(self.a, batch.Convert(mark="图", color="#ffffff",
                                                   font=self.app.font().toString(), anchor=4))
        self.assertGreater(txt.getchannel("G").getextrema()[1], 0)
        with self.assertRaisesRegex(ValueError, "尺寸"):
            batch.transform(pic, batch.Convert(size_mode=4, width=64000, height=64000))

    def animation(self, fmt="PNG", poster=False, almost_same=False):
        path = self.root / ("动画" + batch.FORMATS[fmt])
        colors = ("red", "green", "blue")
        frames = [Image.new("RGBA", (32, 20), "red" if almost_same else color) for color in colors]
        if almost_same:
            for j, frame in enumerate(frames):
                frame.putpixel((0, 0), (0, 15*j, 0, 255))
        if poster:
            frames.insert(0, Image.new("RGBA", (32, 20), "yellow"))
        frames[0].save(path, format=fmt, append_images=frames[1:], save_all=True,
                       default_image=poster, loop=2 if fmt == "GIF" else 3,
                       lossless=True, duration=[40, 90, 170])
        return path

    def test_animation_matrix_timing_resize_and_image_watermark(self):
        for source in ("GIF", "PNG", "WEBP"):
            path = self.animation(source)
            before = path.read_bytes()
            for target in ("GIF", "PNG", "WEBP"):
                with self.subTest(source=source, target=target):
                    opt = batch.Convert(fmt=target, preserve_animation=True, clockwise=90,
                                        size_mode=2, width=40, logo=str(self.b), opacity=100, anchor=4)
                    job = batch._Export(None, "convert", [path], self.root, opt)
                    job.run()
                    self.assertFalse(job.errors)
                    self.assertEqual(len(job.outputs), 1)
                    self.assertNotEqual(job.outputs[0], path)
                    with Image.open(job.outputs[0]) as result:
                        self.assertEqual((result.format, result.n_frames, result.size), (target, 3, (40, 64)))
                        self.assertEqual(result.info["loop"], 2 if target == "GIF" else 3)
                        for i, duration in enumerate((40, 90, 170)):
                            result.seek(i)
                            pixels = result.convert("RGB")
                            self.assertEqual(result.info["duration"], duration)
                            self.assertGreater(pixels.getpixel((3, 5))[i], 115)
                            self.assertEqual(pixels.getpixel((20, 32)), (0, 0, 255))
            self.assertEqual(before, path.read_bytes())

    def test_default_original_format_percentage_and_mixed_inputs(self):
        jpg = self.root/"照 片.JPEG"
        webp = self.root/"贴纸.webp"
        alias = self.root/"改错扩展名.JPG"
        Image.new("RGB", (32, 20), "red").save(jpg)
        Image.new("RGBA", (32, 20), (0, 0, 255, 127)).save(webp)
        alias.write_bytes(self.a.read_bytes())
        paths = [jpg, self.a, webp, alias]
        before = [p.read_bytes() for p in paths]
        d = batch.BatchDialog(paths)
        self.addCleanup(d.close)
        self.assertEqual(d.format.currentText(), "使用原始图像格式")
        self.assertEqual((d.size_mode.currentIndex(), d.percent.value(), d.percent_slider.value()),
                         (5, 100, 100))
        self.assertTrue(d.preserve_animation.isChecked())
        d.percent.setValue(444)
        self.assertEqual(d.percent_slider.value(), 444)
        d.percent_slider.setValue(50)
        self.assertEqual(d.percent.value(), 50)
        opt = d._options()
        job = batch._Export(None, "convert", paths, self.root, opt)
        job.run()
        self.assertFalse(job.errors, job.errors)
        self.assertEqual(len(job.outputs), 4)
        self.assertEqual(opt.fmt, batch.ORIGINAL)
        self.assertEqual([f.suffix for f in job.outputs], [".JPEG", ".png", ".webp", ".png"])
        for out, fmt, size in zip(job.outputs, ("JPEG", "PNG", "WEBP", "PNG"),
                                  ((16, 10), (24, 12), (16, 10), (24, 12))):
            self.assertNotIn(out, paths)
            with Image.open(out) as image:
                self.assertEqual((image.format, image.size), (fmt, size))
                if fmt == "WEBP":
                    self.assertEqual(image.convert("RGBA").getpixel((2, 2))[3], 127)
        self.assertEqual([p.read_bytes() for p in paths], before)

    def test_original_animation_and_multipage_tiff(self):
        tiff = self.root / "两页.tiff"
        Image.new("RGBA", (18, 10), (54, 60, 170, 150)).save(
            tiff, save_all=True, append_images=[Image.new("RGB", (22, 18), "red")])
        opt = batch.Convert(percent=50)
        for fmt in ("GIF", "PNG", "WEBP"):
            path = self.animation(fmt)
            out = batch.convert_one(path, opt, self.root)
            with Image.open(out) as result:
                self.assertEqual((result.format, result.size, result.n_frames), (fmt, (16, 10), 3))
                for i, duration in enumerate((40, 90, 170)):
                    result.seek(i)
                    result.load()
                    self.assertEqual(result.info["duration"], duration)
        before = tiff.read_bytes()
        out = batch.convert_one(tiff, opt, self.root)
        self.assertEqual(out.suffix, ".tiff")
        with Image.open(out) as result:
            self.assertEqual((result.format, result.size, result.n_frames), ("TIFF", (9, 5), 2))
            self.assertEqual(result.convert("RGBA").getpixel((1, 1))[3], 150)
            result.seek(1)
            self.assertEqual(result.size, (11, 9))
            self.assertEqual(result.convert("RGB").getpixel((1, 1)), (255, 0, 0))
        self.assertEqual(before, tiff.read_bytes())
        def stop(label, i, count):
            if i == 1:
                raise batch._Cancelled()
        with self.assertRaises(batch._Cancelled):
            batch.convert_one(tiff, opt, self.root, tick=stop)
        self.assertFalse(list(self.root.glob("*.part")))
        self.assertEqual(len(list(self.root.glob("*.tiff"))), 2)

    def test_original_rejects_non_writer_and_offers_explicit_output(self):
        path = self.root / "样本.ppm"
        Image.new("RGB", (16, 18), "lime").save(path)
        before = path.read_bytes()
        job = batch._Export(None, "convert", [path, self.a], self.root, batch.Convert())
        job.run()
        self.assertEqual(len(job.errors), 1)
        self.assertIn("不支持以原始格式 PPM", job.errors[0])
        self.assertIn("PNG", job.errors[0])
        self.assertEqual(len(job.outputs), 1)
        self.assertNotEqual(job.outputs[0], self.a)
        out = batch.convert_one(path, batch.Convert(fmt="PNG"), self.root)
        self.assertEqual(out.suffix, ".png")
        self.assertEqual(path.read_bytes(), before)
        self.assertFalse(list(self.root.glob("*.part")))

    def test_watermark_alias_and_preview_encoder(self):
        d = batch.BatchDialog(self.paths, mode="watermark")
        self.addCleanup(d.close)
        d.setAttribute(batch.Qt.WA_DontShowOnScreen, True)
        d.show()
        self.app.processEvents()
        self.assertEqual(d.mode, "convert")
        self.assertIs(d.focusWidget(), d.mark)
        self.assertEqual(d.stamp.currentIndex(), 1)
        self.assertEqual(d.logo_scale.value(), 100)
        self.assertEqual((d.transparency.value(), d.opacity.value()), (0, 100))
        self.assertEqual((d.anchor_grid.checkedId(), d.anchor.currentIndex()), (0, 0))
        self.assertFalse(d.mark_width.isVisible() or d.width_px.isVisible())
        self.assertEqual(d.submit.text(), "开始添加水印")
        with self.assertRaisesRegex(ValueError, "请选择水印图片"):
            d._options()
        d.mark.setText(str(self.b))
        d.anchor.setCurrentIndex(4)
        self.assertEqual(d.anchor_grid.checkedId(), 4)
        image, opt = batch._preview_image(self.a, d._options())
        self.assertEqual(opt.fmt, "PNG")
        self.assertGreater(image.getpixel((24, 12))[2], 80)
        d.format.setCurrentText("WEBP")
        self.assertFalse(d.preserve_animation.isChecked())
        d.preserve_animation.click()
        d.format.setCurrentText("GIF")
        self.assertTrue(d.preserve_animation.isChecked())
        d.format.setCurrentText("JPEG")
        with self.assertRaisesRegex(ValueError, "保留动画"):
            d._options()
        d.preserve_animation.click()
        d.max_kb.setValue(12)
        self.assertEqual(d._options().max_kb, 12)
        d.format.setCurrentText("PNG")
        self.assertEqual(d._options().max_kb, 0)

    def test_original_pixel_watermark_positions_and_opacity(self):
        logo = self.root / "水印.png"
        Image.new("RGBA", (8, 6), (0, 0, 255, 255)).save(logo)
        d = batch.BatchDialog(self.paths, mode="watermark")
        self.addCleanup(d.close)
        d.mark.setText(str(logo))
        before = self.a.read_bytes()
        for i, expected in enumerate(((40, 18), (20, 18), (0, 18), (40, 9), (20, 9),
                                      (0, 9), (40, 0), (20, 0), (0, 0))):
            d.anchor_grid.button(i).click()
            image = batch.transform(self.a, d._options())
            x, y = expected
            self.assertEqual(image.getchannel("B").getbbox(), (x, y, x + 8, y + 6))
        d.logo_slider.setValue(50)
        d.alpha_slider.setValue(25)
        opt = d._options()
        self.assertEqual((opt.logo_scale, opt.opacity, opt.anchor), (50, 75, 8))
        out = batch.convert_one(self.a, opt, self.root)
        self.assertNotEqual(out, self.a)
        with Image.open(out) as result:
            self.assertEqual(result.getchannel("B").getbbox(), (0, 0, 4, 3))
            self.assertAlmostEqual(result.getpixel((2, 2))[2], 191, delta=1)
        self.assertEqual(before, self.a.read_bytes())
        d.transparency.setValue(100)
        self.assertIsNone(batch.transform(self.a, d._options()).getchannel("B").getbbox())
        with self.assertRaisesRegex(ValueError, "水印大小"):
            batch.transform(self.a, batch.Convert(logo=str(logo), logo_scale=0))

    def test_text_and_general_conversion_keep_relative_sizing(self):
        text = batch.BatchDialog(self.paths, mode="text")
        self.addCleanup(text.close)
        text.setAttribute(batch.Qt.WA_DontShowOnScreen, True)
        text.show()
        self.app.processEvents()
        self.assertEqual(text.stamp.currentIndex(), 0)
        self.assertIs(text.focusWidget(), text.mark)
        text.mark.setText("文字")
        self.assertEqual(text._options().mark, "文字")
        d = batch.BatchDialog(self.paths, mode="convert")
        self.addCleanup(d.close)
        d.stamp.setCurrentIndex(1)
        d.mark.setText(str(self.b))
        d.mark_width.setValue(10)
        opt = d._options()
        self.assertIsNone(opt.logo_scale)
        image = batch.transform(self.a, opt)
        self.assertEqual(image.getchannel("B").getbbox(), (43, 14, 48, 24))

    def test_cover_skipped_in_playback_but_default_converts_first_still(self):
        path = self.animation(poster=True)
        dest = batch.convert_one(path, batch.Convert(fmt="PNG"), self.root)
        with Image.open(dest) as still:
            self.assertEqual(still.n_frames, 1)
            self.assertEqual(still.convert("RGB").getpixel((5, 5)), (255, 255, 0))
        opt = batch.Convert(fmt="WEBP", preserve_animation=True)
        job = batch._Export(None, "convert", [path, self.a], self.root, opt)
        job.run()
        self.assertEqual(len(job.outputs), 2)
        self.assertEqual(len(job.notes), 1)
        self.assertIn("封面", job.notes[0])
        self.assertEqual(batch.transform(path, opt).getpixel((5, 5)), (255, 0, 0, 255))
        with Image.open(job.outputs[0]) as movie:
            self.assertEqual(movie.n_frames, 3)
            self.assertEqual(movie.convert("RGB").getpixel((5, 5)), (255, 0, 0))
        with Image.open(job.outputs[1]) as still:
            self.assertEqual(still.n_frames, 1)

    def test_text_watermark_and_unchanged_duplicate_frames(self):
        path = self.animation(almost_same=True)
        for target in ("PNG", "GIF", "WEBP"):
            opt = batch.Convert(fmt=target, size_mode=6, width=24, height=24,
                                preserve_animation=True, mark="A", mark_width=50, anchor=4, opacity=100)
            out = batch.convert_one(path, opt, self.root)
            with Image.open(out) as movie:
                self.assertEqual(movie.n_frames, 3)
                decoded = []
                for i in range(3):
                    movie.seek(i)
                    decoded.append(movie.convert("RGBA"))
                    self.assertGreater(decoded[-1].getchannel("B").getextrema()[1], 100)
                self.assertEqual(decoded[0].tobytes(), decoded[2].tobytes())

    def test_animation_rejects_unsafe_export_without_partial_files(self):
        path = self.animation()
        before = path.read_bytes()
        for opt in (batch.Convert(fmt="JPEG", preserve_animation=True),
                    batch.Convert(fmt="WEBP", max_kb=10, preserve_animation=True),
                    batch.Convert(fmt="PNG", preserve_animation=True, size_mode=4, width=9200, height=200)):
            job = batch._Export(None, "convert", [path], self.root, opt)
            job.run()
            self.assertEqual(len(job.errors), 1)
            self.assertFalse(job.outputs)
        self.assertEqual(before, path.read_bytes())
        self.assertFalse(list(self.root.glob("*.part")))
        self.assertEqual(len(list(self.root.iterdir())), 3)

    def test_cancel_during_animation_encoding(self):
        path = self.animation()
        job = batch._Export(None, "convert", [path], self.root,
                            batch.Convert(fmt="PNG", preserve_animation=True))

        def interrupt(label, index, total):
            if label == "编码并校验" and index == 1:
                raise batch._Cancelled()

        with patch.object(job, "animation_tick", side_effect=interrupt):
            job.run()
        self.assertTrue(job.cancelled)
        self.assertFalse(job.errors or job.outputs)
        self.assertFalse(list(self.root.glob("*.part")))
        self.assertEqual(len(list(self.root.iterdir())), 3)

    def test_animated_conversion_in_ui_thread_worker(self):
        path = self.animation("GIF")
        d = batch.BatchDialog([path])
        self.addCleanup(d.close)
        d.format.setCurrentText("WEBP")
        d.preserve_animation.setChecked(True)
        d.mark.setText("千千看图")
        d.anchor.setCurrentIndex(4)
        with patch.object(batch, "_message") as message:
            d._execute()
            loop = QEventLoop()
            d._job.finished.connect(loop.quit)
            QTimer.singleShot(5000, loop.quit)
            loop.exec()
        self.assertFalse(message.called, message.call_args)
        self.assertIsNone(d._job)
        self.assertEqual(len(d._outputs), 1)
        with Image.open(d._outputs[0]) as movie:
            self.assertEqual((movie.format, movie.n_frames), ("WEBP", 3))
            for i in range(3):
                movie.seek(i)
                self.assertGreater(movie.convert("RGB").getchannel("RGB"[(i+1) % 3]).getextrema()[1], 0)

    def test_exif_filter_presets_and_unsupported_animation_ui(self):
        path = self.root / "旋转.jpg"
        exif = Image.Exif()
        exif[274] = 6
        Image.new("RGB", (18, 32), "lime").save(path, exif=exif)
        d = batch.BatchDialog([path, self.a])
        self.addCleanup(d.close)
        d.only_oriented.setChecked(True)
        d.preset.setCurrentIndex(4)
        self.assertEqual((d.width_px.value(), d.height_px.value()), (1280, 720))
        self.assertEqual(d.size_mode.currentIndex(), 1)
        d.size_mode.setCurrentIndex(0)
        d.format.setCurrentText("JPEG")
        d.preserve_animation.setChecked(True)
        with self.assertRaisesRegex(ValueError, "保留动画"):
            d._options()
        d.format.setCurrentText("PNG")
        self.assertFalse(d.max_kb.isEnabled())
        job = batch._Export(None, "convert", [path, self.a], self.root, d._options())
        job.run()
        self.assertEqual((len(job.errors), len(job.outputs), job.skipped), (0, 1, 1))
        with Image.open(job.outputs[0]) as rotated:
            self.assertEqual(rotated.size, (32, 18))
            self.assertNotIn(274, rotated.getexif())

    def test_static_batch_readback_and_failure_atomicity(self):
        target = self.root / "副本"
        original = self.a.read_bytes()
        for fmt in batch.FORMATS:
            with self.subTest(fmt=fmt):
                output = batch.convert_one(self.a, batch.Convert(fmt=fmt), target)
                with Image.open(output) as check:
                    self.assertEqual(check.format, fmt)
                    check.load()
        def wrong_size(image, opt, file):
            Image.new("RGB", (2, 2)).save(file, "PNG")
        with patch.object(batch, "encode", wrong_size), self.assertRaisesRegex(ValueError, "尺寸"):
            batch.convert_one(self.a, batch.Convert(), self.root)
        self.assertEqual(self.a.read_bytes(), original)
        self.assertFalse(list(self.root.glob("*.part")))
        self.assertEqual(set(self.root.glob("*.png")), set(self.paths))

    def test_batch_thumbnail_matches_editor_and_preserves_alpha(self):
        import images
        img = Image.new("RGBA", (800,470), (120,40,60,47))
        img.paste("#ffee00", (137, 110, 590, 224))
        img.save(self.a)
        dest = batch.convert_one(self.a, batch.Convert(size_mode=batch.THUMBNAIL_MODE), self.root)
        expected = img.resize((100,58), images.resize_filter(img.size,(100,58)))
        self.assertEqual(dest.read_bytes(), images.encode(expected,"png"))
        with Image.open(dest) as out:
            self.assertEqual(out.convert("RGBA").tobytes(), expected.tobytes())

    def test_batch_and_print_convert_embedded_lab_profile_to_srgb(self):
        from PIL import ImageCms
        image = Image.new("LAB", (48,24), (140,185,166))
        icc = ImageCms.ImageCmsProfile(ImageCms.createProfile("LAB"))
        lab = self.root / "颜色.tif"
        image.save(lab, icc_profile=icc.tobytes())
        expected = ImageCms.profileToProfile(image, icc, ImageCms.createProfile("sRGB"),
                                            outputMode="RGB").getpixel((0,0))
        converted = batch.convert_one(lab, batch.Convert(fmt="PNG"), self.root)
        with Image.open(converted) as out:
            self.assertEqual(out.convert("RGB").getpixel((0,0)), expected)
            self.assertNotIn("icc_profile", out.info)
        _, item = next(batch.print_items([lab], 240,120,0,1,False))
        self.assertEqual(item.pixelColor(0,0).getRgb()[:3], expected)

    def test_formats_and_never_overwrite(self):
        original = self.a.read_bytes()
        for fmt, ext in batch.FORMATS.items():
            with self.subTest(fmt=fmt):
                opt = batch.Convert(fmt=fmt, max_kb=4)
                img = batch.transform(self.a, opt)
                result = batch.export_file(self.root, self.a.stem + ext, lambda f: batch.encode(img, opt, f))
                self.assertNotEqual(result, self.a)
                with Image.open(result) as saved:
                    self.assertEqual(saved.format, fmt)
                    saved.load()
                if fmt in ("JPEG", "WEBP"):
                    self.assertLessEqual(result.stat().st_size, 4096)
        with self.assertRaises(ValueError):
            batch.export_file(self.root, "../bad.jpg", lambda f: f.write(b"bad"))
        with self.assertRaises(OSError):
            batch.export_file(self.root, "bad.jpg", lambda f: (_ for _ in ()).throw(OSError("oops")))
        self.assertEqual(original, self.a.read_bytes())
        self.assertFalse(list(self.root.glob("*.part")))

    def test_collage_and_gif(self):
        for idx, expected in enumerate(((102, 28), (52, 126), (66, 28))):
            img = batch.collage(self.paths, lambda: None, cols=2, width=48, height=24, gap=2, layout=idx)
            self.assertEqual(img.size, expected)
        buf = io.BytesIO()
        batch.make_gif(self.paths, buf, lambda: None, width=48, height=24, interval=200)
        with Image.open(buf) as gif:
            self.assertEqual(gif.n_frames, 2)
            self.assertEqual(gif.info["duration"], 200)
        with self.assertRaises(ValueError):
            batch.make_gif([self.a], buf, lambda: None)

    def test_pdf_and_mixed_print(self):
        out = self.root / "多页.pdf"
        with out.open("wb") as f:
            batch.make_pdf(self.paths, f, lambda: None, paper=3, dpi=36)
        reader = PdfReader(io.BytesIO(out.read_bytes()))
        self.assertEqual(reader.metadata.creator, "千千看图")
        self.assertEqual(len(reader.pages), 2)
        self.assertGreater(reader.pages[0].mediabox.width, reader.pages[0].mediabox.height)
        self.assertLess(reader.pages[1].mediabox.width, reader.pages[1].mediabox.height)
        printed = self.root / "print.pdf"
        printer = QPrinter()
        printer.setOutputFormat(QPrinter.OutputFormat.PdfFormat)
        printer.setOutputFileName(str(printed))
        printer.setResolution(72)
        batch.print_pages(printer, [self.a, out], rows=2, labels=True)
        self.assertEqual(PdfReader(io.BytesIO(printed.read_bytes())).metadata.creator, "千千看图")
        self.assertEqual(len(PdfReader(io.BytesIO(printed.read_bytes())).pages), 2)
        self.assertEqual(len(list(batch.print_items([self.a, out], 48, 48, 2, 3, False))), 1)

    def test_ui_export(self):
        d = batch.BatchDialog(self.paths)
        d.show()
        self.app.processEvents()
        self.assertEqual(d.table.rowCount(), 2)
        d._sort()
        self.assertEqual(d._paths, [self.b,self.a])
        for mode in batch.MODES:
            d.action.setCurrentIndex(d._modes.index(mode))
            self.assertEqual(d.mode, mode)
            if mode in ("rename", "print"):
                continue
            if mode == "orient":
                rotated = self.root / "to-rotate.png"
                exif = Image.Exif()
                exif[274] = 6
                Image.new("RGB", (40, 15), "green").save(rotated, exif=exif)
                d._add([rotated])
            d.dpi.setValue(36)
            d.cw.setValue(45)
            d.ch.setValue(45)
            d.gw.setValue(45)
            d.gh.setValue(45)
            with patch.object(batch, "_message") as message:
                d._execute()
                job = d._job
                loop = QEventLoop()
                job.finished.connect(loop.quit)
                QTimer.singleShot(5000,loop.quit)
                loop.exec()
                self.assertIsNone(d._job)
                self.assertFalse(message.called, message.call_args)
                self.assertTrue(d._outputs)
                self.assertTrue(all(path.is_file() for path in d._outputs))
        d.close()

    def test_rename_tabs_padding_and_preview_conflict(self):
        from PySide6.QtWidgets import QWidget
        parent = QWidget()
        parent.setAttribute(batch.Qt.WA_DontShowOnScreen, True)
        parent.show()
        self.addCleanup(parent.close)
        d = batch.BatchDialog(self.paths, parent, mode="rename")
        self.addCleanup(d.close)
        self.assertEqual([d.rename_tabs.tabText(i) for i in range(3)], ["整体", "替换", "添加 / 删除"])
        d.hide_main.setChecked(True)
        self.assertFalse(parent.isVisible())
        d.template.setText("#_*")
        d.digits.setValue(3)
        d.pad.setChecked(False)
        self.assertEqual(d.table.item(0, 1).text(), "1_红色10.png")
        d.sequence.setCurrentIndex(2)
        self.assertEqual(d.table.item(0, 1).text(), "a_红色10.png")
        self.assertFalse(d.pad.isEnabled())
        d.template.setText("同名")
        self.assertFalse(d.submit.isEnabled())
        self.assertIn("冲突", d.status.text())
        d.resolve.setChecked(True)
        self.assertTrue(d.submit.isEnabled())
        self.assertEqual(d.table.item(1, 1).text(), "同名 (2).png")
        d.hide_main.setChecked(False)
        self.assertTrue(parent.isVisible())
        d.find.setText("红色")
        d.repl.setText("橙")
        d._replace_only()
        self.assertEqual(d.table.item(0, 1).text(), "橙10.png")
        d.prefix.setText("样片 ")
        d.postfix.setText(" 新")
        d.remove_text.setText("色")
        d.delete_at.setValue(2)
        d.delete_enabled.setChecked(True)
        d.delete_count.setValue(1)
        d.insert.setText("💡")
        d.position.setValue(1)
        d._change_only()
        self.assertEqual(d.table.item(0, 1).text(), "样片 💡红0 新.png")
        d.hide_main.setChecked(True)
        d.reject()
        self.assertTrue(parent.isVisible())
        with self.assertRaises(ValueError):
            batch.rename_plan(self.paths, start=1, step=-1, sequence=1)

    def _orient_photo(self):
        path = self.root / "旋转.png"
        image = Image.new("RGBA", (24, 12), (127, 0, 0, 11))
        image.putpixel((0, 0), (255, 20, 0, 255))
        exif = Image.Exif()
        exif[274] = 6
        image.save(path, exif=exif)
        return path

    def test_orient_guard_rollback_and_non_clobber(self):
        photo = self._orient_photo()
        initial = photo.read_bytes()
        stamp = batch.fingerprint(photo)
        with self.assertRaisesRegex(ValueError, "变更"):
            batch.orient_original(photo, (0, 0, 0, 0))
        with self.assertRaisesRegex(ValueError, "单帧"):
            photo_anim = self.animation()
            batch.orient_original(photo_anim, batch.fingerprint(photo_anim))
        self.assertIsNone(batch.orient_original(self.a, batch.fingerprint(self.a)))
        existing = photo.with_name(photo.name + ".original.bak")
        existing.write_bytes(b"keep")
        move = batch._move

        def block_stage(old, new):
            if old.suffix == ".part":
                raise PermissionError("simulated write failure")
            move(old, new)
        with patch.object(batch, "_move", block_stage), self.assertRaisesRegex(OSError, "已还原"):
            batch.orient_original(photo, stamp)
        self.assertEqual(photo.read_bytes(), initial)
        self.assertFalse(list(self.root.glob("*.part")))
        backup = batch.orient_original(photo, stamp)
        self.assertEqual(backup.read_bytes(), initial)
        self.assertEqual(existing.read_bytes(), b"keep")
        with Image.open(photo) as result:
            self.assertEqual(result.size, (12, 24))
            self.assertEqual(result.getpixel((11, 0)), (255, 20, 0, 255))
            self.assertEqual(result.getpixel((0, 0))[-1], 11)
            self.assertNotIn(274, result.getexif())

    def test_orient_dialog_explicit_confirmation(self):
        photo = self._orient_photo()
        initial = photo.read_bytes()
        d = batch.BatchDialog([photo, self.a], mode="orient")
        self.addCleanup(d.close)
        self.assertTrue(d.orient_copy.isChecked())
        self.assertIsInstance(d._options(), batch.Convert)
        d.orient_write.setChecked(True)
        with patch.object(QMessageBox, "question", return_value=QMessageBox.No):
            d._execute()
            self.assertIsNone(d._job)
        self.assertEqual(photo.read_bytes(), initial)
        with patch.object(QMessageBox, "question", return_value=QMessageBox.Yes), patch.object(batch, "_message") as msg:
            d._execute()
            loop = QEventLoop()
            d._job.finished.connect(loop.quit)
            QTimer.singleShot(5000, loop.quit)
            loop.exec()
            msg.assert_not_called()
            self.assertIsNone(d._job)
        self.assertEqual(d.changed_originals, {photo})
        self.assertEqual(len(d._outputs), 1)
        self.assertEqual(d._outputs[0].read_bytes(), initial)
        self.assertIn("跳过 1", d.status.text())
        d.action.setCurrentIndex(d._modes.index("convert"))
        d.action.setCurrentIndex(d._modes.index("orient"))
        self.assertFalse(d.orient_write.isChecked())

    def test_per_file_print_ranges_and_invalid_inputs(self):
        self.assertEqual(batch.print_sequence(6, batch.PrintRule("1，3-5", 2, 1)), [0, 2, 4, 0, 2, 4])
        self.assertEqual(batch.print_sequence(6, batch.PrintRule(" 5 , 2 - 3 , 1", 1, 2)), [1])
        self.assertEqual(batch.print_sequence(3, batch.PrintRule("3,1,1")), [2, 0, 0])
        for rule in (batch.PrintRule("0"), batch.PrintRule("4"), batch.PrintRule("3-2"),
                     batch.PrintRule("1,,3"), batch.PrintRule("1", 1, 2), batch.PrintRule("1", 0)):
            with self.assertRaises(ValueError):
                batch.print_sequence(3, rule)
        with self.assertRaises(ValueError):
            batch.print_sequence(5001, batch.PrintRule("", 2))

    def _print_doc(self):
        pdf = self.root / "文档.pdf"
        with pdf.open("wb") as f:
            batch.make_pdf(self.paths, f, lambda: None, dpi=72)
        return pdf

    def test_print_empty_range_does_not_start_job(self):
        target = self.root / "选页.pdf"
        printer = QPrinter()
        printer.setOutputFormat(QPrinter.OutputFormat.PdfFormat)
        printer.setOutputFileName(str(target))
        printer.setResolution(72)
        # Four items, two per sheet. Only sheets 1 and 2 have content.
        sources = [self.a, self._print_doc(), self.b]
        printer.setFromTo(3, 3)
        with self.assertRaisesRegex(ValueError, "页码范围"):
            batch.print_pages(printer, sources, rows=2)
        self.assertFalse(target.exists())
        printer.setFromTo(2, 2)
        batch.print_pages(printer, sources, rows=2)
        self.assertEqual(len(PdfReader(io.BytesIO(target.read_bytes())).pages), 1)

    def test_print_invalid_first_item_preserves_previous_file(self):
        target = self.root / "已存在.pdf"
        previous = self._print_doc().read_bytes()
        target.write_bytes(previous)
        printer = QPrinter()
        printer.setOutputFormat(QPrinter.OutputFormat.PdfFormat)
        printer.setOutputFileName(str(target))
        with self.assertRaises(FileNotFoundError):
            batch.print_pages(printer, [self.root / "已移走.png"])
        self.assertEqual(target.read_bytes(), previous)
        with self.assertRaisesRegex(ValueError, "间距"):
            batch.print_pages(printer, self.paths, rows=2, gap=1000)
        self.assertEqual(target.read_bytes(), previous)

    def test_print_table_atomic_selection_and_summary(self):
        doc = self._print_doc()
        d = batch.BatchDialog([self.a, doc], mode="print")
        self.addCleanup(d.close)
        self.assertEqual(d.table.columnCount(), 4)
        self.assertEqual(d.table.item(1, 1).text(), "2")
        d._set_print_rules([doc], "2", copies=2)
        self.assertEqual(d.table.item(1, 2).text(), "2")
        self.assertEqual(d.table.item(1, 3).text(), "2")
        before = dict(d.print_rules)
        with self.assertRaises(ValueError):
            d._set_print_rules([doc, self.a], "1-2", copies=3)
        self.assertEqual(d.print_rules, before)
        d._print_preset(1, 2)
        d.print_duplex.setCurrentIndex(2)
        d.print_copies.setValue(3)
        self.assertTrue(d.print_lines.isChecked())
        self.assertIn("每批 3 页", d.print_info.text())
        self.assertIn("预计 3 张纸", d.print_info.text())
        d.print_scale.setCurrentIndex(2)
        d.print_percent.setValue(150)
        self.assertEqual(d._print_layout().percent, 150)
        self.assertFalse(d.print_fit.isEnabled())
        d._sort()
        self.assertEqual(d.print_rules[doc].copies, 2)
        d._clear()
        self.assertFalse(d.print_rules)
        self.assertFalse(d.submit.isEnabled())

    def test_print_ranges_duplicate_order_ai_and_ofd(self):
        from test_ofd import fixture
        from zipfile import ZipFile

        doc = self._print_doc()
        ai = self.root / "兼容.ai"
        ai.write_bytes(doc.read_bytes())
        ofd = self.root / "图形.ofd"
        with ZipFile(ofd, "x") as z:
            for name, body in fixture().items():
                z.writestr(name, body)
        d = batch.BatchDialog([self.root], mode="print")
        self.addCleanup(d.close)
        self.assertEqual(d._print_counts[ai], 2)
        self.assertEqual(d._print_counts[ofd], 2)
        self.assertTrue(d.submit.isEnabled())
        rules = {doc: batch.PrintRule("2,1", 2), ai: batch.PrintRule("1-2", 1, 2),
                 ofd: batch.PrintRule("1")}
        rows = list(batch.print_items([doc, ai, ofd], 64, 48, 1, 6, False, rules))
        self.assertEqual([r[0] for r in rows], ["文档.pdf · 1", "文档.pdf · 2", "文档.pdf · 1",
                                               "兼容.ai · 2", "图形.ofd · 1"])
        self.assertGreater(rows[0][1].pixelColor(10, 10).red(), 225)
        self.assertGreater(rows[1][1].pixelColor(10, 10).blue(), 225)
        ai.write_bytes(b"%!PS-Adobe-3.0")
        d._refresh()
        self.assertIn("兼容", d.print_info.text())
        self.assertFalse(d.submit.isEnabled())

    def test_print_layout_line_orientation_order_and_scale(self):
        from contextlib import closing
        import pypdfium2 as pdfium

        def render(layout, name, rows=2, cols=2):
            printed = self.root / name
            printer = QPrinter()
            printer.setOutputFormat(QPrinter.OutputFormat.PdfFormat)
            printer.setOutputFileName(str(printed))
            printer.setResolution(72)
            batch.print_pages(printer, self.paths, rows=rows, cols=cols, gap=6, layout=layout)
            with closing(pdfium.PdfDocument(printed)) as doc, closing(doc[0]) as page:
                with closing(page.render(scale=1)) as bmp:
                    return bmp.to_pil().convert("RGB").copy()

        img = render(batch.PrintLayout(lines=True, column_first=True), "vertical.pdf")
        w, h = img.size
        self.assertLess(img.getpixel((w//4, h//4))[2], 20)
        self.assertLess(img.getpixel((w//4, 3*h//4))[0], 20)
        self.assertEqual(img.getpixel((3*w//4, h//4)), (255, 255, 255))
        self.assertLess(min(img.crop((w//2-2, 20, w//2+2, h-20)).convert("L").getextrema()), 199)
        img = render(batch.PrintLayout(percent=100, alignment=8), "small.pdf")
        self.assertEqual(img.getpixel((w//4, h//4)), (255, 255, 255))
        self.assertGreater(img.getpixel((15, 15))[0], 220)
        self.assertLess(img.getpixel((15, 15))[1], 30)
        rows = list(batch.print_items([self.a, self._print_doc()], 24, 48, 0, 3, False,
                                      layout=batch.PrintLayout(auto_rotate=True)))
        self.assertTrue(all(im.height() > im.width() for _, im in rows))

    def test_print_doc_permission_and_annotations(self):
        import pypdfium2.raw as raw
        from pypdf import PdfWriter
        from pypdf.annotations import Rectangle

        doc = self.root / "批注.pdf"
        writer = PdfWriter()
        writer.add_blank_page(120, 120)
        writer.add_annotation(0, Rectangle(rect=(15, 15, 105, 105), interior_color="ff0000"))
        with doc.open("wb") as f:
            writer.write(f)
        def center(show):
            rows = list(batch.print_items([doc], 120, 120, 0, 1, False, layout=batch.PrintLayout(annots=show)))
            return rows[0][1].pixelColor(60, 60).getRgb()
        self.assertEqual(center(False), (255, 255, 255, 255))
        self.assertLess(center(True)[1], 20)
        with patch.object(raw, "FPDF_GetDocPermissions", return_value=0):
            with self.assertRaisesRegex(PermissionError, "打印权限"):
                center(False)

    def test_lock_ratio_and_change_preset(self):
        d = batch.BatchDialog(self.paths)
        self.addCleanup(d.close)
        d.size_mode.setCurrentIndex(1)
        d.lock_ratio.setChecked(True)
        d.width_px.setValue(1280)
        self.assertEqual(d.height_px.value(), 720)
        d.preset.setCurrentIndex(1)
        self.assertEqual((d.width_px.value(), d.height_px.value()), (640, 480))
        d.height_px.setValue(240)
        self.assertEqual(d.width_px.value(), 320)
        d.size_mode.setCurrentIndex(2)
        self.assertFalse(d.lock_ratio.isChecked())

    def test_current_range_dialog_uses_reader_page(self):
        from PySide6.QtWidgets import QDialog, QDialogButtonBox, QPushButton, QWidget
        host = QWidget()
        host.current = 1
        host.path = self._print_doc()
        self.addCleanup(host.close)
        d = batch.BatchDialog([host.path], host, "print")
        self.addCleanup(d.close)
        d.table.selectRow(0)

        def click_current():
            dialog = self.app.activeModalWidget()
            if not isinstance(dialog, QDialog):
                return
            button = next((b for b in dialog.findChildren(QPushButton) if b.text() == "当前页面"), None)
            if button is None:
                dialog.reject()
                return
            button.click()
            dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.Ok).click()
        QTimer.singleShot(0, click_current)
        d._edit_print_row()
        self.assertEqual(d.print_rules[host.path], batch.PrintRule("2", 1, 0))
        self.assertIn("每批 1 页", d.print_info.text())

    def test_batch_writeback_reload_main(self):
        from main import Viewer
        from PySide6.QtCore import QSettings
        viewer = Viewer(QSettings(str(self.root/"sample.ini"), QSettings.IniFormat))
        self.addCleanup(viewer.close)
        photo = self._orient_photo()
        viewer.open_paths([str(photo)])
        old_stamp = viewer.loaded_stamp

        def write(dialog):
            batch.orient_original(photo, batch.fingerprint(photo))
            dialog.changed_originals.add(photo)
            return 1
        with patch.object(batch.BatchDialog, "exec", write):
            viewer.batch("orient")
        self.assertNotEqual(old_stamp, viewer.loaded_stamp)
        self.assertEqual(viewer.photo.source_stamp, viewer.loaded_stamp)
        self.assertEqual(viewer.image.size, (12, 24))

    def test_bad_input(self):
        bad = self.root / "bad.png"
        bad.write_bytes(b"invalid")
        job = batch._Export(None, "convert", [self.a,bad], self.root, batch.Convert(fmt="PNG"))
        job.run()
        self.assertEqual(len(job.outputs), 1)
        self.assertEqual(len(job.errors), 1)
        self.assertIn(bad.name, job.errors[0])

    def test_temporary_edit_cannot_swallow_outputs(self):
        with tempfile.TemporaryDirectory(prefix="千千看图-批量-") as folder:
            photo = Path(folder) / "当前编辑.png"
            photo.write_bytes(self.a.read_bytes())
            d = batch.BatchDialog([photo], mode=False)
            self.assertFalse(Path(d.folder.text()).is_relative_to(folder))
            d.folder.setText(str(Path(folder) / "错误目录"))
            with patch.object(batch, "_message") as warning:
                d._execute()
                self.assertIsNone(d._job)
                self.assertTrue(warning.called)
            d.action.setCurrentIndex(d._modes.index("rename"))
            self.assertFalse(d.submit.isEnabled())
            d.close()

    def test_cancel_group_export(self):
        job = batch._Export(None, "gif", self.paths, self.root, ("未完成.gif", {}))
        with patch.object(job, "isInterruptionRequested", side_effect=[False, True]):
            job.run()
        self.assertTrue(job.cancelled)
        self.assertFalse(job.outputs or job.errors)
        self.assertFalse((self.root / "未完成.gif").exists())
        self.assertFalse(list(self.root.glob("*.part")))

    def test_ofd_print_cache_is_safe_after_switching_modes(self):
        with tempfile.TemporaryDirectory(prefix="千千看图-文档-") as folder:
            cache = Path(folder)
            preview = cache / "发票.pdf"
            with preview.open("wb") as f:
                batch.make_pdf(self.paths, f, lambda: None, dpi=36)
            original = preview.read_bytes()
            d = batch.BatchDialog([preview], mode="print")
            self.addCleanup(d.close)
            self.assertTrue(d.submit.isEnabled())
            self.assertFalse(Path(d.folder.text()).resolve().is_relative_to(cache.resolve()))
            d.action.setCurrentIndex(d._modes.index("rename"))
            self.assertFalse(d.submit.isEnabled())
            with self.assertRaises(ValueError):
                d._plan()
            d.action.setCurrentIndex(d._modes.index("convert"))
            d._clear()
            d._add(self.paths)
            for dest in (cache, cache / "嵌套" / "导出"):
                d.folder.setText(str(dest))
                with patch.object(batch, "_message") as warning:
                    d._execute()
                    self.assertIsNone(d._job)
                    self.assertTrue(warning.called)
            self.assertEqual(preview.read_bytes(), original)
            self.assertEqual(list(cache.iterdir()), [preview])


if __name__ == "__main__":
    unittest.main()

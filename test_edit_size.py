"""Regression tests for optional reduced-size editing in the viewer."""
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PIL import Image
from PySide6.QtCore import QEvent, QPointF, QSettings, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QDialog, QLabel, QMessageBox, QPushButton

from editor import EditorDialog
from main import Viewer, create_app


class DirectToolTests(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = create_app()

    def setUp(self):
        self.source = Image.new("RGBA", (800, 470), (224, 234, 246, 200))
        self.source.paste("red", (0, 0, 40, 40))
        self.pixels = self.source.tobytes()

    def open(self, tool, *, classic=False):
        parent = None
        if classic:
            parent = QDialog()
            parent.config = {"classic": True}
            self.addCleanup(parent.deleteLater)
        editor = EditorDialog(self.source, parent, tool=tool)
        editor.setAttribute(Qt.WA_DontShowOnScreen)
        editor.resize(1090, 710)
        editor.show()
        self.app.processEvents()
        self.addCleanup(editor.deleteLater)
        self.addCleanup(editor.close)
        return editor

    def tearDown(self):
        self.assertEqual(self.source.tobytes(), self.pixels)

    def test_classic_thumbnail_uses_original_scale_and_recenters_after_zoom(self):
        ed = self.open("resize", classic=True)
        ed.preset_mode.click()
        ed.preview()
        self.app.processEvents()
        left, right = ed.before_view, ed.view
        self.assertEqual((left.world, right.world), ((800, 470), (100, 58)))
        self.assertAlmostEqual(right.scale(), left.scale())
        self.assertAlmostEqual(right.world[0] * right.scale(), left.world[0] * left.scale() / 8)
        self.assertAlmostEqual(right.origin().x() + 50 * right.scale(), right.width() / 2)
        self.assertAlmostEqual(right.origin().y() + 29 * right.scale(), right.height() / 2)
        # Test the painted content as well as the coordinate mapping.
        frame = right.grab().toImage()
        center = frame.rect().center()
        background = frame.pixelColor(0, 0)
        self.assertNotEqual(frame.pixelColor(center), background)
        self.assertEqual(frame.pixelColor(frame.width() // 4, center.y()), background)
        anchor = QPointF(right.width() / 2 + 8, right.height() / 2 + 4)
        pixel = right.point(anchor)
        right.zoom_to(2.0, anchor)
        self.assertEqual(right.scale(), 2.0)
        self.assertAlmostEqual((right.point(anchor) - pixel).manhattanLength(), 0)
        right.zoom_to()
        self.assertEqual(right.offset, QPointF())
        self.assertAlmostEqual(right.scale(), left.scale())

    def test_classic_enlargement_fits_both_images_even_with_bounded_preview(self):
        ed = self.open("resize", classic=True)
        ed.scale_size(250)
        ed.preview()
        self.app.processEvents()
        left, right = ed.before_view, ed.view
        self.assertEqual(right.world, (2000, 1175))
        self.assertEqual(right.bitmap.width(), 1280)
        self.assertAlmostEqual(left.scale(), right.scale())
        for surface in (left, right):
            self.assertGreaterEqual(surface.origin().x(), 13.99)
            self.assertGreaterEqual(surface.origin().y(), 13.99)
        ed.lock.setChecked(False)
        ed.width_px.setValue(100)
        ed.preview()
        self.assertEqual(right.world, (100, 1175))
        self.assertAlmostEqual(right.scale(), left.scale())
        self.assertGreaterEqual(right.origin().y(), 13.99)
        self.assertGreaterEqual(left.origin().x(), 13.99)

    def test_resize_compare_percent_lock_and_undo(self):
        ed = self.open("resize")
        self.assertTrue(ed.before_view.isVisible() and ed.view.isVisible())
        self.assertLess(ed.before_pane.x(), ed.view.x())
        self.assertFalse(ed.pending())
        self.assertTrue(ed.lock.isChecked())
        self.assertEqual(ed.percent.value(), 100)
        self.assertIn("800 × 470", ed.before_info.text())
        self.assertIn("800 × 470", ed.after_info.text())
        ed.percent_slider.setValue(50)
        ed.preview()
        self.assertEqual((ed.width_px.value(), ed.height_px.value()), (400, 235))
        self.assertEqual(ed.view.world, (400, 235))
        self.assertEqual(ed.before_view.world, (800, 470))
        self.assertIn("400 × 235", ed.after_info.text())
        self.assertEqual(ed.current.size, self.source.size)
        ed.width_px.setValue(640)
        self.assertEqual((ed.height_px.value(), ed.percent.value()), (376, 80))
        ed.percent.setValue(250)
        self.assertEqual(ed.percent_slider.value(), 250)
        self.assertEqual((ed.width_px.value(), ed.height_px.value()), (2000, 1175))
        ed.percent.setValue(75)
        self.assertTrue(ed.apply())
        self.assertEqual(ed.current.size, (600, 352))
        self.assertEqual(ed.before_view.world, ed.current.size)
        self.assertEqual(ed.percent.value(), 100)
        ed.undo()
        self.assertEqual(ed.current.size, (800, 470))
        ed.common_sizes.setCurrentIndex(1)
        ed.preview()
        self.assertEqual(ed.view.world, (100, 58))
        self.assertGreater(ed.view.scale(), ed.before_view.scale())
        ed.accept()
        self.assertEqual(ed.result_image.size, (100, 58))

    def test_preset_round_trip_preserves_custom_dimensions(self):
        ed = self.open("resize", classic=True)
        ed.lock.setChecked(False)
        ed.width_px.setValue(403)
        ed.height_px.setValue(237)
        ed.preset_mode.click()
        ed.common_sizes.setCurrentIndex(2)
        ed.preview()
        self.assertEqual(ed.view.world, (320, 188))
        self.assertFalse(ed.width_px.isEnabled())
        ed.pixel_mode.click()
        ed.preview()
        self.assertEqual(ed.view.world, (403, 237))
        ed.preset_mode.click()
        ed.preview()
        self.assertEqual(ed.view.world, (320, 188))
        ed.reset_draft()
        self.assertTrue(ed.pixel_mode.isChecked())
        self.assertEqual(ed.view.world, (800, 470))
        self.assertFalse(ed.save_button.isEnabled())

    def test_comparison_uses_exact_source_for_small_output(self):
        from dialogs import size_label
        from images import encode
        parent = QDialog()
        parent.config = {"classic": True}
        parent.path = "测试图.png"
        self.addCleanup(parent.deleteLater)
        # Image large enough to trigger the 1280-pixel proxy in the left pane.
        src = Image.new("RGBA", (1600, 80), "white")
        for col in range(0, 1600, 3):
            src.putpixel((col, 22), (200, 10, 45, 255))
        ed = EditorDialog(src, parent, "resize")
        self.addCleanup(ed.deleteLater)
        self.assertFalse(ed.small_file.isEnabled())
        ed.preset_mode.click()
        ed.preview()
        self.assertEqual(ed.before_view.bitmap.width(), 1280)
        self.assertEqual(ed.view.world, (100, 5))
        actual = src.resize((100, 5), Image.Resampling.BILINEAR)
        self.assertIn(size_label(len(encode(actual, "png"))), ed.after_info.text())
        self.assertEqual(ed._render(ed.current).tobytes(), actual.tobytes())
        ed.sampling.setCurrentText("像素画 · 最近邻")
        self.assertEqual(ed._render(ed.current).tobytes(),
                         src.resize((100, 5), Image.Resampling.NEAREST).tobytes())
        ed.pixel_mode.click()
        ed.lock.setChecked(False)
        ed.width_px.setValue(120000)
        ed.height_px.setValue(120000)
        ed.preview()
        self.assertIn("无效", ed.after_info.text())
        self.assertFalse(ed.save_requested)

    def test_dimension_export_cancel_does_not_apply(self):
        from dialogs import SaveAs

        ed = self.open("resize")
        ed.scale_size(50)
        sizes = []

        def cancel(dialog):
            sizes.append(dialog.image.size)
            return QDialog.Rejected

        with patch.object(SaveAs, "exec", cancel):
            ed.save_copy()
        self.assertEqual(sizes, [(400, 235)])
        self.assertEqual(ed.current.size, self.source.size)
        self.assertTrue(ed.pending())
        ed.reject()
        self.assertIs(ed.result_image, self.source)

    def test_classic_resize_export_uses_actual_alpha_after_normalization(self):
        from dialogs import SaveAs
        with TemporaryDirectory() as folder:
            for alpha, expected in ((255, "jpg"), (254, "png"), (0, "png")):
                with self.subTest(alpha=alpha):
                    ed = self.open("resize", classic=True)
                    ed.parentWidget().path = str(Path(folder) / "source.png")
                    ed.current = Image.new("RGBA", self.source.size, (33, 45, 65, alpha))
                    ed.scale_size(50)
                    def inspect(dlg):
                        self.assertEqual([dlg.ext.itemText(i) for i in range(3)], ["jpg", "bmp", "png"])
                        self.assertEqual(dlg.ext.currentText(), expected)
                        self.assertTrue(dlg.output.text().endswith("_副本." + expected))
                        return QDialog.Rejected
                    with patch.object(SaveAs, "exec", inspect):
                        ed.save_copy()
                    ed.reject()

    def test_classic_resize_export_returns_to_original_without_committing(self):
        from dialogs import SaveAs
        ed = self.open("resize", classic=True)
        ed.scale_size(50)
        with TemporaryDirectory() as folder:
            p = Path(folder) / "sample.png"
            def save(dlg):
                dlg.ext.setCurrentText("png")
                dlg.output.setText(str(p))
                dlg.save()
                return dlg.result()
            with patch.object(SaveAs, "exec", save):
                ed.save_copy()
            self.assertFalse(ed.isVisible())
            self.assertEqual(ed.result(), QDialog.Rejected)
            self.assertFalse(ed.save_requested)
            with Image.open(p) as im:
                self.assertEqual(im.size, (400, 235))

    def test_crop_direct_has_initial_selection_and_inline_actions(self):
        ed = self.open("crop")
        self.assertEqual(ed.crop_box, (133, 78, 667, 392))
        self.assertEqual([s.value() for s in ed.crop_fields], [133, 78, 534, 314])
        self.assertTrue(ed.crop_bar.isVisible())
        self.assertTrue(ed.view.rect().contains(ed.crop_bar.geometry()))
        self.assertFalse(ed.before_pane.isVisible())
        actions = {b.text(): b for b in ed.crop_bar.findChildren(QPushButton)}
        self.assertEqual(set(actions), {"预览", "另存为", "取消", "完成"})
        ed.show_original(True)
        self.assertFalse(ed.crop_bar.isVisible())
        ed.show_original(False)
        actions["完成"].click()
        self.assertEqual(ed.result(), QDialog.Accepted)
        self.assertEqual(ed.result_image.size, (534, 314))
        self.assertEqual(ed.result_image.getpixel((0, 0)), self.source.getpixel((133, 78)))

    def test_no_implicit_crop_across_tools(self):
        for entry in ("", "resize", "crop", "watermark"):
            with self.subTest(entry=entry):
                ed = self.open(entry)
                if entry != "crop":
                    self.assertIsNone(ed.crop_box)
                ed.set_mode("rotate")
                self.assertFalse(ed.crop_bar.isVisible())
                self.assertFalse(ed.pending() or ed.undo_stack)
                ed.set_mode("crop")
                self.assertIsNone(ed.crop_box)
                ed.accept()
                self.assertIs(ed.result_image, self.source)
        ed = self.open("crop")
        ed.set_crop((0, 0, 130, 80))
        ed.set_mode("resize")
        self.assertEqual(ed.current.size, (130, 80))

    def test_crop_preview_cancel_aborts_editor(self):
        ed = self.open("crop")

        def cancel(dialog):
            next(b for b in dialog.findChildren(QPushButton) if b.text() == "取消").click()
            return dialog.result()

        with patch.object(QDialog, "exec", cancel):
            ed.preview_crop()
        self.assertFalse(ed.isVisible())
        self.assertIs(ed.result_image, self.source)
        self.assertEqual(ed.result(), QDialog.Rejected)


class EditSizeTests(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = create_app()

    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.file = root / "长图.png"
        Image.new("RGBA", (64, 8192), (255, 0, 0, 200)).save(self.file)
        self.contents = self.file.read_bytes()
        self.viewer = Viewer(QSettings(str(root / "settings.ini"), QSettings.IniFormat))
        self.viewer.setAttribute(Qt.WA_DontShowOnScreen, True)
        self.viewer.show()
        self.viewer.open_paths([str(self.file)])
        self.app.processEvents()
        self.original = self.viewer.image

    def tearDown(self):
        self.viewer.dirty = False
        self.viewer.close()
        self.viewer.deleteLater()
        self.app.sendPostedEvents(None, QEvent.DeferredDelete)
        self.assertEqual(self.file.read_bytes(), self.contents)

    def edit(self, operation=None, cancel=False):
        def run(editor):
            self.working = editor.current.size
            self.labels = [label.text() for label in editor.findChildren(QLabel)]
            if operation:
                operation(editor)
            if cancel:
                editor.reject()
            else:
                editor.accept()
            return editor.result()

        with patch.object(EditorDialog, "exec", run), patch.object(QMessageBox, "warning") as warning:
            self.viewer.edit()
            warning.assert_not_called()

    def test_accept_no_edits_keeps_full_size_and_history(self):
        self.viewer.config["optimize"] = True
        self.edit()
        self.assertEqual(self.working, (32, 4096))
        self.assertIs(self.viewer.image, self.original)
        self.assertFalse(self.viewer.dirty or self.viewer.undo_list)
        self.assertTrue(any("64 × 8192" in label and "32 × 4096" in label for label in self.labels))

    def test_cancel_undo_restore_and_reset_leave_original(self):
        self.viewer.config["optimize"] = True
        for action in ("cancel", "undo", "restore", "reset"):
            def change(editor):
                editor.preset.setCurrentText("反色")
                if action == "reset":
                    editor.reset_draft()
                else:
                    editor.apply()
                    if action == "undo":
                        editor.undo()
                    elif action == "restore":
                        editor.restore()

            with self.subTest(action=action):
                self.edit(change, cancel=action == "cancel")
                self.assertIs(self.viewer.image, self.original)
                self.assertFalse(self.viewer.dirty or self.viewer.undo_list)

    def test_optimized_edit_keeps_original_until_confirmed_write(self):
        self.viewer.config["optimize"] = True
        self.edit(lambda ed: ed.preset.setCurrentText("反色"))
        self.assertEqual(self.viewer.image.size, (32, 4096))
        self.assertEqual(self.viewer.image.getpixel((0, 0)), (0, 255, 255, 200))
        self.assertTrue(self.viewer.dirty)
        with patch.object(QMessageBox, "question", return_value=QMessageBox.No) as ask:
            self.viewer.save_original()
            ask.assert_called_once()
            self.assertIn("备份", ask.call_args.args[2])
        self.viewer.history(False)
        self.assertIs(self.viewer.image, self.original)
        self.assertFalse(self.viewer.dirty)
        self.edit()
        self.viewer.history(True)
        self.assertEqual(self.viewer.image.size, (32, 4096))
        self.assertTrue(self.viewer.dirty)

    def test_original_resolution_with_optimization_disabled(self):
        self.assertTrue(self.viewer.config["optimize"])
        self.viewer.config["optimize"] = False
        self.edit(lambda ed: ed.preset.setCurrentText("反色"))
        self.assertEqual(self.viewer.image.size, self.original.size)
        self.assertEqual(self.working, self.original.size)
        self.assertTrue(self.viewer.dirty)
        self.assertEqual(self.viewer.image.getpixel((0, 0)), (0, 255, 255, 200))
        self.assertFalse(any("缩小编辑" in label for label in self.labels))

    def test_classic_save_requests_confirmation_without_implicit_write(self):
        self.viewer.config.update(classic=True, optimize=False)
        def action(editor):
            editor.scale_size(50)
            editor.preview()
            self.assertTrue(editor.save_button.isEnabled())
            editor.save_button.click()
            self.assertTrue(editor.save_requested)
            return editor.result()
        with patch.object(EditorDialog, "exec", action), patch.object(
                QMessageBox, "question", return_value=QMessageBox.No) as ask:
            self.viewer.edit("resize")
        ask.assert_called_once()
        self.assertIn("备份", ask.call_args.args[2])
        self.assertTrue(self.viewer.dirty)
        self.assertEqual(self.viewer.image.size, (32, 4096))
        self.assertEqual(self.file.read_bytes(), self.contents)
        self.assertFalse(list(self.file.parent.glob("*.bak")))

    def test_confirmed_save_writes_exact_quality_and_keeps_backup(self):
        from images import encode
        image_file = self.file.with_name("校验.jpg")
        image = Image.new("RGB", (290, 105), "white")
        image.paste("red", (0, 0, 110, 55))
        image.save(image_file, "JPEG")
        initial = image_file.read_bytes()
        self.viewer.config.update(classic=True, optimize=False)
        self.viewer.open_paths([str(image_file)])
        target = self.viewer.image.resize((145, 52), Image.Resampling.LANCZOS)
        expected = encode(target, "jpg", 75)
        def action(editor):
            editor.scale_size(50)
            editor.small_file.click()
            editor.save_button.click()
            return editor.result()
        with patch.object(EditorDialog, "exec", action), patch.object(
                QMessageBox, "question", return_value=QMessageBox.Yes) as ask:
            self.viewer.edit("resize")
        ask.assert_called_once()
        self.assertEqual(image_file.read_bytes(), expected)
        self.assertEqual(image_file.with_name("校验.jpg.original.bak").read_bytes(), initial)
        self.assertFalse(self.viewer.dirty)

    def test_crop_on_classic_canvas_supports_toggling_fields_and_double_click(self):
        self.viewer.config["classic"] = True
        self.viewer.resize(1070, 700)
        self.app.processEvents()
        ed = EditorDialog(Image.new("RGBA", (800, 470), "cyan"), self.viewer, "crop")
        ed.setAttribute(Qt.WA_DontShowOnScreen)
        ed.show()
        self.app.processEvents()
        self.assertTrue(ed.overlay_crop)
        self.assertTrue(ed.crop_bar.isVisible())
        self.assertFalse(ed.crop_ratio.isVisible())
        ed.crop_options.click()
        self.app.processEvents()
        self.assertTrue(ed.crop_ratio.isVisible())
        ed.crop_options.click()
        self.app.processEvents()
        QTest.mouseDClick(ed.view, Qt.LeftButton, pos=ed.view.rect().center())
        self.assertEqual(ed.result(), QDialog.Accepted)
        self.assertEqual(ed.result_image.size, (534, 314))

    def test_restart_full_size_from_crop(self):
        editor = EditorDialog(self.original, tool="crop", optimize=True)
        self.addCleanup(editor.deleteLater)
        with patch.object(QMessageBox, "question") as ask:
            editor.full_size.click()
            ask.assert_not_called()
        self.assertFalse(editor.reduced)
        self.assertTrue(editor.full_size.isHidden())
        self.assertEqual(editor.current.size, self.original.size)
        self.assertEqual(editor.crop_box, (10, 1365, 54, 6827))
        editor.set_mode("adjust")
        editor.preset.setCurrentText("反色")
        editor.accept()
        self.assertEqual(editor.result_image.size, self.original.size)
        self.assertEqual(editor.result_image.getpixel((0, 0)), (0, 255, 255, 200))

    def test_full_size_does_not_drop_work_on_cancel(self):
        editor = EditorDialog(self.original, optimize=True)
        self.addCleanup(editor.deleteLater)
        editor.preset.setCurrentText("反色")
        with patch.object(QMessageBox, "question", return_value=QMessageBox.No):
            editor.full_size.click()
        self.assertTrue(editor.pending())
        editor.apply()
        self.assertTrue(editor.undo_stack)
        with patch.object(QMessageBox, "question", return_value=QMessageBox.Yes):
            editor.full_size.click()
        self.assertEqual(editor.current.size, self.original.size)
        self.assertFalse(editor.undo_stack or editor.redo_stack or editor.pending())
        editor.accept()
        self.assertIs(editor.result_image, self.original)

    def test_threshold_and_single_pixel_panorama(self):
        for width in (4095, 4096, 4097):
            with self.subTest(width=width):
                source = Image.new("RGBA", (width, 1), "blue")
                editor = EditorDialog(source, optimize=True)
                try:
                    self.assertEqual(editor.reduced, width > 4096)
                    self.assertEqual(editor.current.size, (min(width, 4096), 1))
                    editor.accept()
                    self.assertIs(editor.result_image, source)
                    self.assertEqual(source.size, (width, 1))
                finally:
                    editor.deleteLater()

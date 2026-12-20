"""Exercise capture on a synthetic frozen pixmap. No desktop or clipboard access."""

import tempfile
from pathlib import Path
from unittest import TestCase
from unittest.mock import Mock, patch

from PIL import Image, ImageChops
from PySide6.QtCore import QPoint, QRect, Qt
from PySide6.QtGui import QColor, QPixmap
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QColorDialog, QDialog, QInputDialog

import capture


class SyntheticScreen:
    def __init__(self, scale=2):
        self.scale = scale

    def geometry(self):
        return QRect(-720, 0, 720, 480)

    def grabWindow(self, window):
        assert window == 0
        shot = QPixmap(round(720 * self.scale), round(480 * self.scale))
        shot.setDevicePixelRatio(self.scale)
        shot.fill(QColor("#e8f2fc"))
        return shot


class CaptureTests(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def dialog(self, scale=2):
        dlg = capture.CaptureDialog(SyntheticScreen(scale))
        dlg.setAttribute(Qt.WA_DontShowOnScreen)
        dlg.show()
        self.app.processEvents()
        self.addCleanup(dlg.deleteLater)
        self.addCleanup(dlg.close)
        return dlg

    def drag(self, dlg, start=(100, 90), end=(399, 249)):
        QTest.mousePress(dlg, Qt.LeftButton, pos=QPoint(*start))
        QTest.mouseMove(dlg, QPoint(*end))
        QTest.mouseRelease(dlg, Qt.LeftButton, pos=QPoint(*end))
        self.app.processEvents()

    def test_selection_waits_for_finish_and_preserves_native_pixels(self):
        d = self.dialog()
        self.drag(d)
        self.assertTrue(d.bar.isVisible() and d.isVisible())
        self.assertIsNone(d.image)
        self.assertFalse(d.grab().isNull())
        self.assertTrue(d.rect().contains(d.bar.geometry()))
        self.assertGreater(d.bar.y(), d.selection.bottom())
        self.assertEqual(d.pixels(), QRect(200, 180, 600, 320))
        QTest.mouseClick(d.buttons["finish"], Qt.LeftButton)
        self.assertEqual(d.result(), QDialog.Accepted)
        self.assertEqual(d.image.size, (600, 320))
        self.assertEqual(d.image.getpixel((0, 0)), (232, 242, 252, 255))
        self.assertEqual(d.image.getpixel((599, 319)), d.image.getpixel((0, 0)))

    def test_marks_are_clipped_and_undo_restores_the_frozen_selection(self):
        d = self.dialog()
        self.drag(d)
        original = d.render_selection()
        for brush in ("rect", "ellipse", "arrow", "pen"):
            with self.subTest(brush=brush):
                d.buttons[brush].click()
                self.assertEqual(d.tool, brush)
                self.drag(d, (125, 115), (356, 206))
                after = d.render_selection()
                diff = ImageChops.difference(original, after).convert("RGB").getbbox()
                self.assertIsNotNone(diff)
                self.assertLess(diff[0], 75)
                self.assertGreater(diff[2], 500)
                QTest.keyClick(d, Qt.Key_Z, Qt.ControlModifier)
                self.assertFalse(d.buttons["undo"].isEnabled())
                self.assertEqual(d.render_selection().tobytes(), original.tobytes())
        self.drag(d, (130, 120), (600, 120))
        QTest.keyClick(d, Qt.Key_Return)
        self.assertEqual(d.result(), QDialog.Accepted)
        self.assertEqual(d.image.size, original.size)
        self.assertEqual(d.image.getpixel((599, 60))[:3], (228, 56, 50))

    def test_cancel_with_edited_selection_returns_no_image(self):
        for route in ("cancel", "escape", "right"):
            with self.subTest(route=route):
                d = self.dialog()
                self.drag(d)
                d.buttons["rect"].click()
                self.drag(d, (120, 125), (320, 210))
                self.assertTrue(d.marks)
                if route == "escape":
                    QTest.keyClick(d, Qt.Key_Escape)
                elif route == "right":
                    QTest.mouseClick(d, Qt.RightButton)
                else:
                    d.buttons["cancel"].click()
                self.assertFalse(d.isVisible())
                self.assertEqual(d.result(), QDialog.Rejected)
                self.assertIsNone(d.image)

    def test_tiny_drag_reverse_resize_move_and_fractional_dpi(self):
        d = self.dialog(1.25)
        self.drag(d, (20, 19), (21, 20))
        QTest.keyClick(d, Qt.Key_Return)
        self.assertTrue(d.isVisible())
        self.assertFalse(d.bar.isVisible())
        self.drag(d, (399, 249), (100, 90))
        self.assertEqual(d.selection, QRect(100, 90, 300, 160))
        self.drag(d, (399, 249), (419, 289))
        self.assertEqual(d.selection, QRect(100, 90, 320, 200))
        self.drag(d, (300, 130), (699, 465))
        self.assertEqual(d.selection, QRect(400, 280, 320, 200))
        self.assertTrue(d.rect().contains(d.bar.geometry()))
        self.assertLess(d.bar.geometry().bottom(), d.selection.top())
        QTest.keyClick(d, Qt.Key_Return)
        self.assertEqual(d.image.size, (400, 250))

    def test_text_and_color_cancel_then_finish(self):
        d = self.dialog(1)
        self.drag(d)
        with patch.object(QColorDialog, "getColor", return_value=QColor("#136802")):
            d.buttons["color"].click()
        d.buttons["text"].click()
        with patch.object(QInputDialog, "getMultiLineText", side_effect=[("", False), ("A1\nB2", True)]):
            QTest.mouseClick(d, Qt.LeftButton, pos=QPoint(180, 135))
            self.assertFalse(d.marks)
            QTest.mouseClick(d, Qt.LeftButton, pos=QPoint(180, 135))
        self.assertEqual(d.marks[0][3], "A1\nB2")
        self.assertEqual(d.marks[0][2].name(), "#136802")
        d.accept()
        self.assertNotEqual(d.image.getextrema()[0][0], 232)

    def test_save_dialog_cancel_and_png_output(self):
        d = self.dialog()
        self.drag(d)
        with patch.object(capture.SaveAs, "exec", return_value=QDialog.Rejected):
            QTest.keyClick(d, Qt.Key_S, Qt.ControlModifier)
        self.assertTrue(d.isVisible())
        self.assertIsNone(d.image)
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / "标注.png"

            def to_file(dialog):
                dialog.ext.setCurrentText("png")
                dialog.output.setText(str(target))
                dialog.save()
                return dialog.result()

            d.buttons["arrow"].click()
            self.drag(d, (150, 125), (342, 201))
            with patch.object(capture.SaveAs, "exec", to_file):
                d.buttons["save"].click()
            self.assertEqual(d.result(), QDialog.Accepted)
            with Image.open(target) as saved:
                self.assertEqual(saved.convert("RGBA").tobytes(), d.image.tobytes())

    def test_monitor_switch_is_explicit_and_uses_target_pixel_ratio(self):
        first, second = SyntheticScreen(1.25), SyntheticScreen(2)
        d = capture.CaptureDialog(first)
        d.screens = [first, second]
        self.addCleanup(d.deleteLater)
        QTest.keyClick(d, Qt.Key_Tab)
        self.assertEqual(d.result(), d.SWITCH)
        self.assertIs(d.next_screen, second)
        other = capture.CaptureDialog(d.next_screen)
        self.addCleanup(other.deleteLater)
        other.screens = d.screens
        QTest.keyClick(other, Qt.Key_A, Qt.ControlModifier)
        QTest.keyClick(other, Qt.Key_Tab)
        self.assertIsNone(other.next_screen)
        self.assertEqual(other.pixels(), QRect(0, 0, 1440, 960))
        other.accept()
        self.assertEqual(other.image.size, (1440, 960))

    def test_full_selection_keeps_existing_marks_and_does_not_move_them(self):
        d = self.dialog(1.25)
        self.drag(d)
        before = d.selection
        d.buttons["rect"].click()
        self.drag(d, (132, 115), (270, 165))
        QTest.keyClick(d, Qt.Key_A, Qt.ControlModifier)
        self.assertEqual(before, d.selection)
        self.assertEqual(len(d.marks), 1)

    def test_viewer_delivers_only_the_accepted_region_once(self):
        import main
        for accepted in (True, False):
            host = Mock()
            host.confirm.return_value = True

            def complete(dialog):
                dialog.setAttribute(Qt.WA_DontShowOnScreen)
                self.drag(dialog)
                if accepted:
                    dialog.accept()
                else:
                    dialog.reject()
                return dialog.result()

            with (patch.object(main, "QApplication") as application,
                  patch.object(main, "QCursor") as cursor,
                  patch.object(main, "QTimer") as timer,
                  patch.object(main, "message") as error,
                  patch.object(capture.CaptureDialog, "exec", complete)):
                cursor.pos.return_value = QPoint(0, 0)
                application.screenAt.return_value = SyntheticScreen()
                main.Viewer.capture(host)
                host.hide.assert_called_once()
                timer.singleShot.call_args.args[1]()
                error.assert_not_called()
            host.activateWindow.assert_called_once()
            host.edit.assert_not_called()
            if accepted:
                host.copy.assert_called_once_with()
                host.temporary.assert_called_once()
                self.assertEqual(host.temporary.call_args.args[0].size, (600, 320))
            else:
                host.copy.assert_not_called()
                host.temporary.assert_not_called()

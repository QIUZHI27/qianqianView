"""Small offscreen fixtures. No user images are opened or written."""
import os
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PIL import Image
from PySide6.QtCore import QPointF, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QMessageBox

from editor import BRUSHES, FILTERS, EditorDialog, _inside_box, _pil_image, _qimage, color_adjust


class EditorTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setStyle("Fusion")

    def setUp(self):
        self.source = Image.new("RGBA", (240, 160), "#373f45")
        self.source.paste((240, 64, 55, 210), (0, 0, 119, 160))
        self.before = self.source.tobytes()
        self.ed = EditorDialog(self.source)
        self.ed.resize(1000, 650)
        self.ed.show()
        self.app.processEvents()

    def tearDown(self):
        self.assertEqual(self.before, self.source.tobytes())
        self.ed.close()
        self.ed.deleteLater()
        self.app.processEvents()

    def drag(self, start, end):
        view = self.ed.view
        a, b = [(view.origin() + QPointF(*p) * view.scale()).toPoint() for p in (start, end)]
        QTest.mousePress(view, Qt.MouseButton.LeftButton, pos=a)
        QTest.mouseMove(view, b)
        QTest.mouseRelease(view, Qt.MouseButton.LeftButton, pos=b)
        self.app.processEvents()

    def test_exact_qimage_round_trip_and_alpha(self):
        self.assertEqual(_pil_image(_qimage(self.source)).tobytes(), self.before)
        for preset in FILTERS:
            with self.subTest(preset=preset):
                edited = color_adjust(self.source, preset, {"色温": 30, "暗部": -32, "高光": 45})
                self.assertEqual(edited.getchannel("A").tobytes(), self.source.getchannel("A").tobytes())
                self.assertNotEqual(edited.tobytes(), self.before)

    def test_preview_apply_undo_redo(self):
        ed = self.ed
        ed.controls["亮度"].setValue(-100)
        ed.preview()
        self.assertEqual(ed.view.bitmap.pixelColor(1, 1).red(), 0)
        self.assertEqual(ed.current.tobytes(), self.before)
        ed.show_original(True)
        self.assertEqual(ed.view.bitmap.pixelColor(1, 1).red(), 240)
        ed.show_original(False)
        ed.set_mode("crop")
        self.assertEqual(ed.current.getpixel((1, 1)), (0, 0, 0, 210))
        ed.undo()
        self.assertEqual(ed.current.tobytes(), self.before)
        ed.redo()
        self.assertEqual(ed.current.getpixel((1, 1))[0], 0)
        ed.restore()
        self.assertEqual(ed.current.tobytes(), self.before)

    def test_crop_drag_reverse_and_move(self):
        ed = self.ed
        ed.set_mode("crop")
        self.drag((120, 80), (120, 80))
        self.assertFalse(ed.pending())
        self.drag((150, 120), (30, 20))
        self.assertEqual(ed.crop_box, (30, 20, 150, 120))
        self.drag((70, 60), (105, 80))
        self.assertEqual(ed.crop_box, (65, 40, 185, 140))
        ed.ellipse.setChecked(True)
        ed.accept()
        self.assertEqual(ed.result(), QDialog.DialogCode.Accepted)
        self.assertEqual(ed.result_image.size, (120, 100))
        self.assertEqual(ed.result_image.getpixel((0, 0))[3], 0)
        self.assertEqual(ed.result_image.getpixel((60, 50)), self.source.getpixel((125, 90)))

    def test_crop_drag_four_edges_and_arrow_nudge(self):
        ed = self.ed
        ed.set_mode("crop")
        ed.set_crop((50, 30, 150, 130))
        self.drag((50, 80), (30, 82))
        self.assertEqual(ed.crop_box, (30, 30, 150, 130))
        self.drag((90, 30), (91, 10))
        self.assertEqual(ed.crop_box, (30, 10, 150, 130))
        self.drag((150, 70), (170, 60))
        self.assertEqual(ed.crop_box, (30, 10, 170, 130))
        self.drag((100, 130), (88, 120))
        self.assertEqual(ed.crop_box, (30, 10, 170, 120))
        QTest.keyClick(ed.view, Qt.Key_Right)
        QTest.keyClick(ed.view, Qt.Key_Up, Qt.ShiftModifier)
        QTest.keyClick(ed.view, Qt.Key_Up, Qt.ShiftModifier)
        self.assertEqual(ed.crop_box, (31, 0, 171, 110))

    def test_crop_drag_aspect_edge_keeps_center_and_stays_inside(self):
        ed = self.ed
        ed.set_mode("crop")
        ed.crop_ratio.setCurrentText("1 ∶ 1")
        self.drag((200, 80), (160, 60))
        self.assertEqual(ed.crop_box, (40, 20, 160, 140))
        self.drag((100, 20), (110, -1))
        self.assertEqual(ed.crop_box, (30, 0, 170, 140))
        self.drag((170, 70), (240, 90))
        self.assertEqual(ed.crop_box, (30, 0, 190, 160))

    def test_crop_bounds_aspect_and_resize(self):
        self.assertEqual(_inside_box(QPointF(-1, -1), QPointF(10, 100), (7, 10)), (0, 0, 7, 10))
        self.assertEqual(_inside_box(QPointF(1, 1), QPointF(1, 1), (1, 1)), (0, 0, 1, 1))
        ed = self.ed
        ed.set_mode("crop")
        ed.crop_ratio.setCurrentIndex(2)
        self.assertEqual(ed.crop_box, (40, 0, 200, 160))
        ed.crop_fields[2].setValue(90)
        self.assertEqual(ed.crop_box, (40, 0, 130, 90))
        ed.set_mode("resize")
        ed.width_px.setValue(45)
        self.assertEqual(ed.height_px.value(), 45)
        ed.lock.setChecked(False)
        ed.height_px.setValue(120)
        ed.accept()
        self.assertEqual(ed.result_image.size, (45, 120))

    def test_block_excessive_resize_and_preserve_current(self):
        ed = self.ed
        ed.set_mode("resize")
        ed.width_px.setValue(140000)
        with patch.object(QMessageBox, "warning") as warning:
            ed.accept()
            warning.assert_called_once()
        self.assertNotEqual(ed.result(), QDialog.DialogCode.Accepted)
        self.assertEqual(ed.current.tobytes(), self.before)

    def test_all_drawing_tools_and_undo(self):
        ed = self.ed
        for name in BRUSHES:
            with self.subTest(name=name):
                ed.set_mode(name)
                ed.thickness.setValue(12)
                self.drag((35, 35), (201, 100))
                self.assertNotEqual(ed.current.tobytes(), self.before)
                ed.undo()
                self.assertEqual(ed.current.tobytes(), self.before)

    def test_text_watermark_and_cancel(self):
        ed = self.ed
        ed.set_mode("watermark")
        ed.text.setPlainText("图注\nSample")
        ed.tile_text.setChecked(True)
        ed.text_angle.setValue(-33)
        self.drag((50, 30), (100, 100))
        self.assertTrue(ed.apply())
        self.assertNotEqual(ed.current.tobytes(), self.before)
        ed.undo()
        ed.text_logo = _qimage(Image.new("RGBA", (32, 18), "white"))
        ed.text_angle.setValue(0)
        ed.tile_text.setChecked(False)
        ed.text_alpha.setValue(100)
        self.assertTrue(ed.apply())
        self.assertEqual(ed.current.getpixel((120, 80)), (255, 255, 255, 255))
        ed.reject()
        self.assertEqual(ed.result(), QDialog.DialogCode.Rejected)
        self.assertIs(ed.result_image, self.source)

    def test_border_and_rotation(self):
        ed = self.ed
        ed.set_mode("rotate")
        ed.transpose(Image.Transpose.FLIP_LEFT_RIGHT)
        self.assertEqual(ed.current.getpixel((0, 0)), self.source.getpixel((239, 0)))
        ed.angle.setValue(90)
        ed.set_mode("border")
        self.assertEqual(ed.current.size, (160, 240))
        ed.frame_px.setValue(5)
        ed.bottom_margin.setChecked(True)
        ed.corner.setValue(5)
        ed.accept()
        self.assertEqual(ed.result_image.size, (170, 260))
        self.assertEqual(ed.result_image.getpixel((0, 0))[3], 0)
        self.assertEqual(ed.result_image.getpixel((10, 2)), (255, 255, 255, 255))

    def test_single_pixel_crop(self):
        ed = EditorDialog(Image.new("RGB", (1, 1), "red"), tool="crop")
        ed.center_crop()
        ed.accept()
        self.assertEqual(ed.result_image.size, (1, 1))
        ed.deleteLater()

    def test_thin_panorama_preview_preserves_geometry(self):
        ed = EditorDialog(Image.new("RGB", (6500, 1), "red"))
        ed.preset.setCurrentText("黑白")
        ed.preview()
        self.assertEqual(ed.view.world, (6500, 1))
        ed.accept()
        self.assertEqual(ed.result_image.size, (6500, 1))
        ed.deleteLater()


if __name__ == "__main__":
    unittest.main()

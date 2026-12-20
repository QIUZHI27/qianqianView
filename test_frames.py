"""Synthetic animation checks. Ignore format defaults and verify decoded frames."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PIL import Image
from PySide6.QtWidgets import QApplication, QDialog, QMessageBox
from PySide6.QtTest import QTest

import frames as f


class FrameChecks(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.source = self.root / "原始动图.png"
        self.colors = [Image.new("RGBA", (36, 24), color) for color in ("red", "lime", "blue")]
        self.colors[2].putpixel((2, 2), (0, 0, 0, 0))
        self.colors[0].save(self.source, save_all=True, append_images=self.colors[1:],
                            duration=[30, 70, 110], loop=0)
        self.original = self.source.read_bytes()

    def tearDown(self):
        self.assertEqual(self.source.read_bytes(), self.original)
        self.assertFalse(list(self.root.glob("*.part")))

    def test_exact_repeated_frames_alpha_and_duration(self):
        model = f.Animation(self.source)
        model.move(2, 0)
        model.duplicate(0)
        model.set_delay(1, 155)
        model.set_delay(2, 1)
        model.set_delay(3, 65535)
        for suffix in ("gif", "apng", "webp"):
            with self.subTest(suffix=suffix):
                path = model.save(self.root / f"结果.{suffix}")
                result = f.Animation(path)
                self.assertEqual(len(result.frames), 4)
                self.assertEqual(result.plays, 0)
                delays = [110, 160, 10, 65530] if suffix == "gif" else [110, 155, 1, 65535]
                self.assertEqual([item.delay for item in result.frames], delays)
                for restored, expected in zip(result.frames, model.frames):
                    self.assertEqual(restored.image.getpixel((3, 3)), expected.image.getpixel((3, 3)))
                    self.assertEqual(restored.image.getpixel((2, 2))[3], expected.image.getpixel((2, 2))[3])
                self.assertFalse(model.changed)

    def test_finite_loop_counts_and_full_transparency(self):
        model = f.Animation(self.source)
        model.replace(1, Image.new("RGBA", model.size))
        model.duplicate(1)
        model.replace(3, Image.new("RGBA", model.size, (12, 63, 38, 140)))
        for suffix in ("gif", "apng", "webp"):
            for plays in (1, 3):
                with self.subTest(suffix=suffix, plays=plays):
                    model.plays = plays
                    path = model.save(self.root / f"limit-{plays}.{suffix}")
                    result = f.Animation(path)
                    self.assertEqual(result.plays, plays)
                    self.assertEqual(len(result.frames), 4)
                    for index in (1, 2):
                        self.assertEqual(result.frames[index].image.getpixel((10, 10))[3], 0)
                    self.assertEqual(result.frames[3].image.getpixel((10, 10))[3],
                                     255 if suffix == "gif" else 140)

    def test_edit_sizes_move_and_delete_limits(self):
        model = f.Animation(self.source)
        model.replace(0, Image.new("RGBA", (4, 8), "yellow"))
        self.assertEqual(model.frames[0].image.getpixel((18, 12)), (255, 255, 0, 255))
        self.assertEqual(model.frames[0].image.getpixel((0, 0))[3], 0)
        model.replace(1, Image.new("RGBA", (200, 200), "green"))
        self.assertEqual(model.frames[1].image.size, model.size)
        model.delete(2)
        with self.assertRaises(ValueError):
            model.delete(1)
        with self.assertRaises(IndexError):
            model.move(0, 2)
        with self.assertRaises(ValueError):
            model.set_delay(0, 65536)
        with self.assertRaises(FileExistsError):
            model.save(self.source)
        with self.assertRaises(ValueError):
            model.save(self.root / "bad.bmp")

    def test_static_rejection_poster_and_memory_limits(self):
        still = self.root / "still.png"
        self.colors[0].save(still)
        with self.assertRaisesRegex(ValueError, "两帧"):
            f.Animation(still)
        poster = self.root / "poster.png"
        self.colors[0].save(poster, save_all=True, default_image=True, append_images=self.colors[1:],
                            duration=[70, 110], loop=2)
        model = f.Animation(poster)
        self.assertTrue(model.warnings)
        self.assertEqual([item.delay for item in model.frames], [70, 110])
        self.assertEqual(model.frames[0].image.getpixel((3, 3)), (0, 255, 0, 255))
        with patch.object(f, "MAX_PIXELS", 2 * 36 * 24):
            with self.assertRaises(ValueError):
                f.Animation(self.source)
            with self.assertRaises(ValueError):
                model.duplicate(0)
        with patch.object(f, "MAX_FRAMES", 2), self.assertRaises(ValueError):
            f.Animation(self.source)
        with self.assertRaises(ValueError):
            f.frame_bounds((8193, 1))
        self.assertFalse(f._pixmap(Image.new("RGBA", (1, 3000)), 72, 54).isNull())

    def test_cancel_and_simulated_frame_loss_leave_no_result(self):
        model = f.Animation(self.source)
        target = self.root / "out.gif"
        model.set_delay(0, 150)

        def cancel(index, total):
            if index >= total // 2:
                raise InterruptedError()

        with self.assertRaises(InterruptedError):
            model.save(target, cancel)
        self.assertFalse(target.exists())
        self.assertTrue(model.changed)
        with patch.object(f, "_gif", side_effect=lambda file, *_: self.colors[0].save(file, "GIF")):
            with self.assertRaisesRegex(OSError, "回读"):
                model.save(target)
        self.assertFalse(target.exists())
        target.write_bytes(b"keep")
        with self.assertRaises(FileExistsError):
            model.save(target)
        self.assertEqual(target.read_bytes(), b"keep")

    def test_dialog_actions_edit_preview_save_and_cancel(self):
        model = f.Animation(self.source)
        dialog = f.FrameDialog(model)
        dialog.show()
        QTest.qWait(40)
        self.assertFalse(dialog.preview.pixmap().isNull())
        dialog.shift(1)
        self.assertEqual(dialog.strip.currentRow(), 1)
        dialog.duplicate()
        self.assertEqual(dialog.strip.count(), 4)
        self.assertEqual(dialog.strip.currentRow(), 2)
        dialog.delay.setValue(250)
        self.assertEqual(model.frames[2].delay, 250)
        dialog.apply_all()
        self.assertEqual([item.delay for item in model.frames], [250] * 4)
        dialog.delete()
        self.assertEqual(len(model.frames), 3)
        with patch.object(f, "EditorDialog") as editor:
            result = editor.return_value
            result.exec.return_value = QDialog.DialogCode.Accepted
            result.result_image = Image.new("RGBA", (8, 8), "white")
            dialog.edit_one()
            result.deleteLater.assert_called_once()
            self.assertEqual(model.frames[2].image.getpixel((18, 12)), (255,) * 4)
            result.exec.return_value = QDialog.DialogCode.Rejected
            result.result_image = self.colors[0]
            dialog.edit_one()
            self.assertEqual(model.frames[2].image.getpixel((18, 12)), (255,) * 4)
        dialog.plays.setValue(1)
        dialog.toggle_play()
        self.assertTrue(dialog.timer.isActive())
        for _ in range(3):
            dialog._advance()
        self.assertFalse(dialog.playing)
        self.assertFalse(dialog.timer.isActive())
        with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.No):
            dialog.reject()
        self.assertTrue(dialog.isVisible())
        output = self.root / "dialog.webp"
        dialog.format.setCurrentIndex(2)
        with patch.object(f.QFileDialog, "getSaveFileName", return_value=(str(output), "")), \
                patch.object(QMessageBox, "warning", side_effect=lambda _, title, msg: self.fail(msg)):
            dialog.save()
        self.assertEqual(dialog.output, output)
        self.assertEqual(len(f.Animation(output).frames), 3)
        dialog.reject()
        self.assertFalse(dialog.isVisible())
        dialog.deleteLater()


if __name__ == "__main__":
    unittest.main()

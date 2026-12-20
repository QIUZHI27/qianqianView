import tempfile
from pathlib import Path
from unittest import TestCase, main
from unittest.mock import patch
from PIL import Image
from PySide6.QtCore import QSettings, Qt, QTimer, QEvent
from PySide6.QtWidgets import QApplication, QMessageBox, QDialog
from PySide6.QtTest import QTest
import images
from main import create_app, Viewer
from widgets import Preferences
from dialogs import SaveAs


class Integration(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = create_app()

    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.root = Path(self.folder.name)
        self.paths = []
        for n, c in [(1, "red"), (2, "green"), (10, "blue")]:
            p = self.root / f"照片{n}.png"
            Image.new("RGB", (60 + n, 45), c).save(p)
            self.paths.append(str(p))
        self.settings = QSettings(str(self.root / "local.ini"), QSettings.IniFormat)
        self.w = Viewer(self.settings)
        self.w.setAttribute(Qt.WA_DontShowOnScreen, True)
        self.w.show()
        self.app.processEvents()
        self.w.open_paths([self.paths[1]])
        self.app.processEvents()

    def tearDown(self):
        self.w.dirty = False
        self.w.close()
        self.w.deleteLater()
        self.app.sendPostedEvents(None, QEvent.DeferredDelete)
        self.folder.cleanup()

    def test_folder_natural_order_thumbnail_and_zoom(self):
        w = self.w
        self.assertEqual(w.paths, self.paths)
        self.assertEqual(w.idx, 1)
        self.assertEqual(w.image.size, (62, 45))
        w.config.update(end=0, thumbs=True)
        w.sync()
        w.load_thumbs()
        self.assertFalse(w.strip.item(1).icon().isNull())
        w.turn(-1)
        w.turn(-1)
        self.assertEqual(w.idx, 2)
        w.config["end"] = 2
        w.turn(1)
        self.assertEqual(w.idx, 2)
        w.canvas.zoom(1.5)
        self.assertAlmostEqual(w.canvas.transform().m11(), 1.5)
        w.canvas.set_mode("actual")
        self.assertEqual(w.canvas.transform().m11(), 1)

    def test_edit_restore_cancel_discard(self):
        w = self.w
        w.rotate(1)
        self.assertEqual(w.image.size, (45, 62))
        self.assertTrue(w.dirty)
        w.history(False)
        self.assertEqual(w.image.size, (62, 45))
        self.assertFalse(w.dirty)
        w.history(True)
        with patch.object(QMessageBox, "question", return_value=QMessageBox.Cancel):
            w.turn(1)
            self.assertEqual(w.idx, 1)
            self.assertTrue(w.dirty)
            self.assertFalse(w.close())
        with patch.object(QMessageBox, "question", return_value=QMessageBox.Discard):
            w.turn(1)
            self.assertEqual(w.idx, 2)
            self.assertFalse(w.dirty)
        with Image.open(self.paths[1]) as file:
            self.assertEqual(file.size, (62, 45))

    def test_manager_filter_sort_favorites(self):
        w = self.w
        w.manage()
        w.search.setText("10")
        w.select_all()
        self.assertEqual(w.selected(), [self.paths[2]])
        w.favorite()
        self.assertEqual(w.favorites, [self.paths[2]])
        w.search.clear()
        w.desc.setChecked(True)
        self.assertEqual(w.paths, self.paths[::-1])
        w.show_favorites()
        self.assertEqual(w.paths, [self.paths[2]])
        self.assertEqual(w.grid.count(), 1)
        w.display(0)
        self.assertTrue(w.star.isChecked())

    def test_save_on_switch_keeps_target(self):
        w = self.w
        w.rotate(1)
        with patch.object(QMessageBox, "question", return_value=QMessageBox.Save):
            QTimer.singleShot(20, lambda: QApplication.activeModalWidget().save())
            w.turn(1)
            self.assertEqual(w.path, self.paths[2])
        with Image.open(self.root / "照片2_副本.png") as cp:
            self.assertEqual(cp.size, (45, 62))

    def test_save_as_collision_and_original(self):
        w = self.w
        w.config["unique_save"] = False
        dialog = SaveAs(w, w.image, w.path)
        dialog.output.setText(w.path)
        with patch.object(QMessageBox, "warning") as warn:
            dialog.save()
            warn.assert_called_once()
        dialog.output.setText(self.paths[0])
        with patch.object(QMessageBox, "question", return_value=QMessageBox.No):
            dialog.save()
        self.assertEqual(dialog.result_path, "")
        new = self.root / "透明副本.png"
        dialog.output.setText(str(new))
        dialog.save()
        self.assertEqual(dialog.result(), QDialog.Accepted)
        self.assertTrue(new.is_file())
        self.assertRaises(FileExistsError, images.write_checked, new, new.read_bytes())

    def test_frames_pause_and_seek(self):
        p = self.root / "二帧.gif"
        Image.new("RGB", (42, 30), "red").save(
            p,
            save_all=True,
            append_images=[Image.new("RGB", (42, 30), "blue")],
            duration=120,
        )
        self.w.open_paths([str(p)])
        self.assertEqual(self.w.photo.frames, 2)
        self.assertTrue(self.w.frames.isActive())
        self.w.play_frames()
        self.assertFalse(self.w.frames.isActive())
        self.w.seek_frame(1)
        self.assertEqual(self.w.image.getpixel((5, 6)), (0, 0, 255, 255))

    def test_slides_and_preferences(self):
        w = self.w
        dlg = Preferences(w, w.config)
        self.assertEqual(dlg.values(), w.config)
        w.config.update(order=0, loop=False, interval=10, effect=4)
        w.slideshow()
        self.assertTrue(w.slide.isActive())
        w.slide_step()
        self.assertEqual(w.idx, 2)
        w.slide_step()
        self.assertFalse(w.slide.isActive())
        self.assertTrue(w.isFullScreen())
        QTest.keyClick(w, Qt.Key_Escape)
        self.assertFalse(w.isFullScreen())

    def test_bad_input_fails_without_changing_edit(self):
        w = self.w
        p = self.root / "bad.png"
        p.write_bytes(b"no")
        w.paths.append(str(p))
        w.fill()
        with patch("main.message") as report:
            w.display(3)
            report.assert_called_once()
        self.assertEqual(w.path, self.paths[1])

    def test_fp_dialog_disposal(self):
        from editor import EditorDialog

        w = self.w
        for op in (w.edit, w.save, w.preferences):
            QTimer.singleShot(20, lambda: QApplication.activeModalWidget().reject())
            op()
            self.app.sendPostedEvents(None, QEvent.DeferredDelete)
        for cls in (EditorDialog, SaveAs, Preferences):
            self.assertEqual(w.findChildren(cls), [])

    def test_save_original_backed_up_and_guarded(self):
        w = self.w
        p = Path(w.path)
        before = p.read_bytes()
        w.rotate(1)
        with patch.object(QMessageBox, "question", return_value=QMessageBox.No):
            w.save_original()
        self.assertTrue(w.dirty)
        self.assertEqual(p.read_bytes(), before)
        with patch.object(QMessageBox, "question", return_value=QMessageBox.Yes):
            w.save_original()
        self.assertFalse(w.dirty)
        self.assertEqual(Path(str(p) + ".original.bak").read_bytes(), before)
        with Image.open(p) as saved:
            self.assertEqual(saved.size, (45, 62))
        w.rotate(1)
        Image.new("RGB", (70, 55), "orange").save(p)
        with patch("main.message") as warning:
            w.save_original()
            warning.assert_called_once()
        with Image.open(p) as saved:
            self.assertEqual(saved.size, (70, 55))

    def test_rename_preserves_frame(self):
        p = self.root / "动画.gif"
        Image.new("RGB", (16, 16), "red").save(
            p, save_all=True, append_images=[Image.new("RGB", (16, 16), "blue")]
        )
        w = self.w
        w.open_paths([p])
        w.pause()
        w.seek_frame(1)
        with patch("main.QInputDialog.getText", return_value=("新名.gif", True)):
            w.rename()
        self.assertEqual(w.photo.index, 1)
        self.assertEqual(w.photo.image.getpixel((1, 1)), (0, 0, 255, 255))
        self.assertEqual(w.slider.value(), 1)
        self.assertTrue((self.root / "新名.gif").exists())

    def test_failed_switch_after_save_has_consistent_image(self):
        w = self.w
        corrupt = self.root / "bad.png"
        corrupt.write_bytes(b"broken")
        w.paths.append(str(corrupt))
        w.fill()
        w.rotate(1)
        with (
            patch.object(QMessageBox, "question", return_value=QMessageBox.Save),
            patch("main.message") as warn,
        ):
            QTimer.singleShot(10, lambda: QApplication.activeModalWidget().save())
            self.assertFalse(w.display(3))
            warn.assert_called_once()
        self.assertFalse(w.dirty)
        self.assertEqual(w.image.size, (62, 45))
        with Image.open(self.root / "照片2_副本.png") as out:
            self.assertEqual(out.size, (45, 62))

    def test_screen_selection_simulated_high_dpi(self):
        from widgets import Grab
        from PySide6.QtGui import QPixmap
        from PySide6.QtCore import QRect, QPoint

        class FakeScreen:
            def geometry(self):
                return QRect(0, 0, 640, 320)

            def grabWindow(self, window):
                pm = QPixmap(1280, 640)
                pm.setDevicePixelRatio(2)
                pm.fill(Qt.red)
                return pm

        dlg = Grab(FakeScreen())
        dlg.setAttribute(Qt.WA_DontShowOnScreen, True)
        dlg.show()
        QTest.mousePress(dlg, Qt.LeftButton, pos=QPoint(100, 110))
        QTest.mouseMove(dlg, QPoint(149, 129))
        self.assertFalse(dlg.grab().isNull())
        QTest.mouseRelease(dlg, Qt.LeftButton, pos=QPoint(149, 129))
        self.assertEqual(dlg.result(), QDialog.Accepted)
        self.assertEqual(dlg.image.size, (100, 40))
        self.assertEqual(dlg.image.getpixel((20, 20)), (255, 0, 0, 255))

    def test_file_association_specs_only(self):
        import integration

        rows = integration.associations(Path(self.root) / "千千看图.exe")
        self.assertTrue(any(name == ".png" for key, name, val in rows))
        self.assertFalse(any("userchoice" in key.lower() for key, _, _ in rows))
        self.assertTrue(any(val.endswith('" "%1"') for _, _, val in rows))
        with self.assertRaises(ValueError):
            integration.associations("python.exe")

    def test_register_and_remove_with_in_memory_registry(self):
        import integration

        # Registry and shell calls are isolated to this test.
        from contextlib import nullcontext
        import sys

        store = {}

        class Registry:
            HKEY_CURRENT_USER = 1
            REG_SZ = 1
            KEY_SET_VALUE = 2

            def OpenKey(self, root, key):
                return nullcontext(key)

            def CreateKeyEx(self, root, key, reserved, flags):
                return nullcontext(key)

            def QueryValueEx(self, key, name):
                if (key, name) not in store:
                    raise FileNotFoundError
                return store[key, name], 1

            def SetValueEx(self, key, name, reserved, kind, val):
                store[key, name] = val

            def DeleteValue(self, key, name):
                del store[key, name]

        exe = self.root / "千千看图.exe"
        with (
            patch.dict(sys.modules, {"winreg": Registry()}),
            patch("ctypes.windll") as system,
        ):
            integration.apply(exe)
            self.assertEqual(len(store), len(integration.associations(exe)))
            with self.assertRaises(ValueError):
                integration.apply(self.root / "other" / "千千看图.exe", True)
            self.assertIn((integration.REGISTERED, integration.APP_NAME), store)
            integration.apply(exe, True)
            self.assertEqual(store, {})
            self.assertEqual(system.shell32.SHChangeNotify.call_count, 2)

    def test_window_does_not_change_default_apps_or_register_hotkey(self):
        self.assertFalse(self.w.hotkey.active)
        self.w.config["recent"] = False
        self.w.apply_config()
        self.assertEqual(self.w.recent, [])
        self.w.turn(1)
        self.assertEqual(self.w.recent, [])


if __name__ == "__main__":
    main()

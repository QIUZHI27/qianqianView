"""Regression checks for unreadable source images and recovery."""
import tempfile
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch

from PIL import Image
from PySide6.QtCore import QEvent, QPoint, QSettings, Qt
from PySide6.QtGui import QWheelEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QMenu, QMessageBox, QPushButton

from main import Viewer, create_app


class FailedImageTest(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = create_app()

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name)
        self.before, self.bad, self.after = [root / name for name in ("1.png", "2坏图.png", "3.png")]
        self.bad.write_bytes(b"invalid PNG")
        Image.new("RGB", (18, 20), "red").save(self.before)
        Image.new("RGB", (21, 22), "blue").save(self.after)
        self.w = Viewer(QSettings(str(root / "local.ini"), QSettings.IniFormat))
        if self.app.platformName() != "offscreen":
            self.w.setAttribute(Qt.WA_DontShowOnScreen)
        self.w.show()
        self.app.processEvents()
        self.notice = self.enterContext(patch("main.message"))

    def tearDown(self):
        self.w.close()
        self.w.deleteLater()
        self.app.sendPostedEvents(None, QEvent.DeferredDelete)

    def open_bad(self):
        self.w.open_paths([str(self.bad)])
        self.app.processEvents()
        self.assertIsNone(self.w.image)
        self.assertIs(self.w.stacked.currentWidget(), self.w.failed_view)
        self.assertEqual(self.w.path, str(self.bad))
        self.notice.assert_not_called()
        return self.w.failed_view

    def test_initial_failure_has_no_modal_or_image_operations(self):
        page = self.open_bad()
        w = self.w
        self.assertEqual(page.badge.text(), "图片错误")
        self.assertLess((page.badge.geometry().center() - page.rect().center()).manhattanLength(), 3)
        self.assertIn(self.bad.name, w.windowTitle())
        self.assertIn("2/3", w.windowTitle())
        self.assertNotIn(str(self.bad), w.recent)
        self.assertFalse(w.statusBar().isVisible())
        self.assertFalse(any(action.isEnabled() for action in w.image_actions))
        self.assertFalse(page.findChild(QPushButton, "failedZoomIn").isEnabled())
        w.full()
        self.assertTrue(w.mask().isEmpty())
        w.full()
        self.assertIn(self.bad.name, w.windowTitle())
        w.apply_preferences(dict(w.config, classic=False))
        self.assertTrue(w.statusBar().isVisible())
        self.assertIn(self.bad.name, w.statusBar().currentMessage())

    def test_retry_after_repair_and_keyboard_navigation(self):
        page = self.open_bad()
        QTest.keyClick(page, Qt.Key_Return)
        self.assertIs(self.w.stacked.currentWidget(), page)
        self.notice.assert_not_called()
        Image.new("RGB", (27, 9), "cyan").save(self.bad)
        QTest.mouseClick(page.badge, Qt.LeftButton)
        self.assertIs(self.w.stacked.currentWidget(), self.w.reader)
        self.assertEqual(self.w.image.size, (27, 9))
        self.assertEqual(self.w.idx, 1)
        self.assertEqual(self.w.recent[0], str(self.bad))
        self.assertTrue(all(action.isEnabled() for action in self.w.image_actions))
        if self.w.isActiveWindow():
            QTest.keyClick(self.w.canvas, Qt.Key_Right)
        else:
            next(action for action in self.w.image_actions if action.text() == "下一张").trigger()
        self.assertEqual(self.w.path, str(self.after))

    def test_repeated_errors_and_next_image(self):
        self.before.write_bytes(b"broken too")
        page = self.open_bad()
        QTest.keyClick(page, Qt.Key_Left)
        self.assertEqual(self.w.path, str(self.before))
        self.assertIn("1/3", self.w.windowTitle())
        QTest.keyClick(page, Qt.Key_Right)
        self.assertEqual(self.w.path, str(self.bad))
        QTest.mouseClick(page.next_button, Qt.LeftButton)
        self.assertEqual(self.w.path, str(self.after))
        self.assertEqual(self.w.image.size, (21, 22))
        self.notice.assert_not_called()

    def test_details_and_more_retry_after_repair(self):
        page = self.open_bad()
        QTest.mouseClick(page.findChild(QPushButton, "failedInfo"), Qt.LeftButton)
        info = page.findChild(QMessageBox)
        self.assertReady(info)
        self.assertEqual(info.textFormat(), Qt.PlainText)
        self.assertIn(self.bad.name, info.text())
        self.assertIn(page.reason, info.text())
        info.close()
        Image.new("RGB", (36, 15), "yellow").save(self.bad)
        QTest.mouseClick(page.more, Qt.LeftButton)
        menu = page.more.findChild(QMenu)
        self.assertReady(menu)
        action = next(a for a in menu.actions() if "重新打开" in a.text())
        menu.close()
        action.trigger()
        self.assertEqual(self.w.image.size, (36, 15))

    def assertReady(self, widget):
        self.assertIsNotNone(widget)
        self.assertTrue(widget.isVisible())

    def test_wheel_respects_disabled_and_page_modes(self):
        page = self.open_bad()
        point = page.rect().center()

        def wheel(modifier):
            event = QWheelEvent(point, page.mapToGlobal(point), QPoint(), QPoint(0, -120),
                                Qt.NoButton, modifier, Qt.NoScrollPhase, False)
            self.app.sendEvent(page, event)

        self.w.config["wheel"] = 3
        wheel(Qt.ControlModifier)
        self.assertEqual(self.w.path, str(self.bad))
        QTest.mouseClick(page.wheel, Qt.LeftButton)
        menu = page.wheel.findChild(QMenu)
        self.assertReady(menu)
        action = menu.actions()[1]
        menu.close()
        action.trigger()
        self.assertEqual(self.w.canvas.wheel, 1)
        self.assertEqual(self.w.settings.value("options/wheel", type=int), 1)
        wheel(Qt.NoModifier)
        self.assertEqual(self.w.path, str(self.after))

    def test_manager_selects_failed_file_and_can_go_back(self):
        page = self.open_bad()
        QTest.mouseClick(page.manage_button, Qt.LeftButton)
        self.assertIs(self.w.stacked.currentWidget(), self.w.manager)
        self.assertEqual(self.w.selected(), [str(self.bad)])
        self.assertNotIn("按回车重试", self.w.statusBar().currentMessage())
        self.w.back()
        self.assertIs(self.w.stacked.currentWidget(), page)
        QTest.mouseClick(page.prev_button, Qt.LeftButton)
        self.assertEqual(self.w.image.size, (18, 20))
        self.notice.assert_not_called()

    def test_failed_turn_keeps_prior_pixels_and_warning(self):
        self.w.open_paths([str(self.before)])
        original = self.w.image
        self.assertFalse(self.w.display(1))
        self.assertIs(self.w.stacked.currentWidget(), self.w.reader)
        self.assertIs(self.w.image, original)
        self.assertEqual(self.w.path, str(self.before))
        self.notice.assert_called_once()
        self.assertIn(self.bad.name, self.notice.call_args.args[1])

    def test_single_broken_file_can_close_without_stale_path(self):
        w = self.w
        w.config["end"] = 2
        w.set_paths([str(self.bad)])
        self.assertIn("1/1", w.windowTitle())
        QTest.keyClick(w.failed_view, Qt.Key_Left)
        self.assertEqual(w.path, str(self.bad))
        self.notice.assert_not_called()
        w.clear()
        self.assertEqual(w.path, "")
        self.assertIs(w.stacked.currentWidget(), w.home)
        self.assertNotIn(self.bad.name, w.windowTitle())

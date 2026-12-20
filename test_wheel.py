"""Exercise the live first-wheel dialog and controls with a private offscreen viewer."""
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PIL import Image
from PySide6.QtCore import QEvent, QPoint, QPointF, QSettings, Qt, QTimer
from PySide6.QtGui import QWheelEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QButtonGroup, QCheckBox, QLabel, QPushButton

import main


class WheelGuideTests(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = main.create_app()

    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        for index, size in enumerate(((64, 64), (100, 90), (250, 2100))):
            Image.new("RGB", size, "blue").save(self.root / f"{index}.png")
        self.windows = []
        self.open()

    def open(self):
        self.settings = QSettings(str(self.root / "prefs.ini"), QSettings.IniFormat)
        self.w = main.Viewer(self.settings)
        self.windows.append(self.w)
        self.w.config["end"] = 2
        self.canvas = self.w.canvas
        self.canvas.enable_wheel_guide(self.w)
        self.w.show()
        self.w.open_paths([str(self.root / "1.png")])
        self.app.processEvents()

    def tearDown(self):
        for window in self.windows:
            window.close()
            window.deleteLater()
        self.app.sendPostedEvents(None, QEvent.DeferredDelete)

    def scroll(self, delta, ctrl=False):
        event = QWheelEvent(QPointF(80, 80), QPointF(80, 80), QPoint(), QPoint(0, delta),
                            Qt.NoButton, Qt.ControlModifier if ctrl else Qt.NoModifier,
                            Qt.NoScrollPhase, False)
        self.app.sendEvent(self.canvas.viewport(), event)
        self.app.processEvents()

    def choose(self, delta, mode=0, remember=True, cancel=False):
        observed = {}

        def respond():
            dlg = QApplication.activeModalWidget()
            if not dlg or dlg.objectName() != "wheelGuide":
                return
            group = dlg.findChild(QButtonGroup)
            box = dlg.findChild(QCheckBox)
            observed["initial"] = (group.checkedId(), len(group.buttons()), box.isChecked())
            group.button(mode).click()
            observed["hint"] = dlg.findChild(QLabel, "guideNote").text()
            box.setChecked(remember)
            if cancel:
                dlg.reject()
            else:
                dlg.findChild(QPushButton).click()

        prior = self.w.config["wheel"]
        QTimer.singleShot(15, respond)
        self.scroll(delta)
        self.assertEqual(observed.get("initial"), (prior, 3, True))
        self.assertIn("翻页" if mode == 0 else "缩放", observed["hint"])

    def test_first_wheel_zoom_feedback_and_skip_across_windows(self):
        x = self.canvas
        self.choose(120)
        self.assertAlmostEqual(x.transform().m11(), 1.1)
        self.assertTrue(self.settings.value("viewer/skipWheelGuide", type=bool))
        tip = x.findChild(QLabel, "wheelZoomTip")
        self.assertTrue(tip.isVisible())
        self.assertEqual(tip.text(), "110%")
        self.assertEqual(tip.geometry().center(), x.viewport().rect().center())
        self.scroll(-120)
        self.assertAlmostEqual(x.transform().m11(), 1.0)
        self.assertEqual(tip.text(), "100%")
        QTest.qWait(1050)
        self.assertFalse(tip.isVisible())
        self.w.close()
        self.open()
        with patch.object(self.canvas, "_choose_wheel") as prompt:
            self.scroll(120)
            prompt.assert_not_called()
        self.assertAlmostEqual(self.canvas.transform().m11(), 1.1)

    def test_page_mode_applies_first_event_and_ctrl_zooms(self):
        self.choose(120, mode=1, remember=False)
        self.assertEqual(self.w.idx, 0)
        self.assertEqual(self.w.config["wheel"], 1)
        self.assertEqual(self.settings.value("options/wheel", type=int), 1)
        self.assertIn("翻页", self.w.playback.wheel.toolTip())
        self.scroll(120, ctrl=True)
        self.assertAlmostEqual(self.canvas.transform().m11(), 1.1)
        self.scroll(-120)
        self.assertEqual(self.w.idx, 1)
        self.assertFalse(self.canvas.findChild(QLabel, "wheelZoomTip").isVisible())
        self.w.close()
        self.open()
        self.choose(-120, mode=1)
        self.assertEqual(self.w.idx, 2)

    def test_ctrl_in_zoom_mode_pages_and_preserves_mode(self):
        self.choose(120)
        self.scroll(-60, ctrl=True)
        self.assertEqual(self.w.idx, 1)
        self.scroll(-60, ctrl=True)
        self.assertEqual(self.w.idx, 2)
        self.scroll(120, ctrl=True)
        self.assertEqual(self.w.idx, 1)
        self.assertEqual(self.w.config["wheel"], 0)
        self.assertAlmostEqual(self.canvas.transform().m11(), 1.0)

    def test_scroll_long_image_then_turn_at_edge(self):
        self.w.display(2)
        self.canvas.set_mode("width")
        bar = self.canvas.verticalScrollBar()
        self.assertGreater(bar.maximum(), 0)
        self.choose(-120, mode=2)
        self.assertGreater(bar.value(), 0)
        self.assertEqual(self.w.idx, 2)
        bar.setValue(bar.minimum())
        self.scroll(120)
        self.assertEqual(self.w.idx, 1)

    def test_cancel_does_not_change_preferences_or_zoom(self):
        self.choose(-120, mode=1, cancel=True)
        self.assertEqual(self.w.idx, 1)
        self.assertEqual(self.w.config["wheel"], 0)
        self.assertFalse(self.settings.contains("viewer/skipWheelGuide"))
        self.assertAlmostEqual(self.canvas.transform().m11(), 1.0)
        self.scroll(-120)
        self.assertAlmostEqual(self.canvas.transform().m11(), 1 / 1.1)

    def test_disabled_wheel_and_nonclassic_step(self):
        with patch.object(self.canvas, "_choose_wheel") as prompt:
            self.scroll(0)
            self.canvas.wheel = 3
            self.scroll(-120)
            self.scroll(120, ctrl=True)
            self.assertAlmostEqual(self.canvas.transform().m11(), 1.0)
            self.assertEqual(self.w.idx, 1)
            self.w.config["classic"] = False
            self.canvas.wheel = 0
            self.scroll(120)
            self.assertAlmostEqual(self.canvas.transform().m11(), 1.15)
            prompt.assert_not_called()

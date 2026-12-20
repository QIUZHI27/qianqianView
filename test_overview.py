"""Offscreen tests for source-pixel zoom, scene navigation and per-viewer options."""
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PIL import Image
from PySide6.QtCore import QEvent, QPoint, QPointF, QSettings, Qt
from PySide6.QtGui import QImage
from PySide6.QtTest import QTest

import main
from widgets import Canvas, Preferences


def image(width, height):
    result = QImage(width, height, QImage.Format_RGB32)
    result.fill(Qt.red)
    return result


class OverviewTests(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = main.create_app()

    def setUp(self):
        c = self.canvas = Canvas()
        c.configure_view(dict(classic=True))
        c.resize(640, 480)
        c.show()
        self.app.processEvents()

    def tearDown(self):
        self.canvas.close()
        self.canvas.deleteLater()
        self.app.sendPostedEvents(None, QEvent.DeferredDelete)

    def test_fit_leaves_inset_only_for_downscaled_images(self):
        c = self.canvas
        with patch.object(c.viewport(), "devicePixelRatioF", return_value=1.75):
            c.resize(1742, 841)
            self.app.processEvents()
            c.show_image(image(480, 2600))
            self.assertEqual(c.zoom_percent(), 56)
            self.assertAlmostEqual(c.transform().m11() * 2600, c.viewport().height() - 10)
            c.set_mode("actual")
            self.assertEqual(c.zoom_percent(), 100)
            c.show_image(image(800, 470))
            self.assertEqual(c.zoom_percent(), 100)

    def test_one_image_pixel_per_physical_pixel_at_175_percent(self):
        c = self.canvas
        emitted = []
        c.zoomed.connect(emitted.append)
        with patch.object(c.viewport(), "devicePixelRatioF", return_value=1.75):
            c.show_image(image(800, 470))
            c.set_mode("actual")
            self.assertEqual(c.sceneRect().size().toTuple(), (800., 470.))
            self.assertEqual(c.viewportTransform().mapRect(c.sceneRect()).size().toSize().toTuple(),
                             (457, 269))
            self.assertFalse(c.overview_panel.isVisible())
            self.assertEqual(emitted[-1], 100)
            c.zoom(1.1)
            c._show_zoom_tip()
            self.assertAlmostEqual(c.transform().m11(), 1.1 / 1.75)
            self.assertEqual(c._zoom_tip.text(), "110%")
            self.assertEqual(emitted[-1], 110)
            c.set_mode("width")
            self.assertAlmostEqual(c.transform().m11() * 800, c.viewport().width())
            self.assertEqual(c.zoom_percent(), 140)
            c.configure_view(dict(classic=False))
            c.set_mode("actual")
            self.assertAlmostEqual(c.transform().m11(), 1.0)
            self.assertFalse(c.overview_panel.isVisible())

    def test_dpi_change_preserves_zoom_and_source_point(self):
        c = self.canvas
        with patch.object(c.viewport(), "devicePixelRatioF", return_value=1.) as ratio:
            c.show_image(image(700, 600))
            c.set_mode("actual")
            c.zoom(1.6)
            ratio.return_value = 2.
            self.app.sendEvent(c, QEvent(QEvent.DevicePixelRatioChange))
            self.assertAlmostEqual(c.transform().m11(), .8)
            self.assertEqual(c.zoom_percent(), 160)
            point = QPointF(123.0, 345.0)
            screen = c.viewportTransform().map(c.item.mapToScene(point))
            inverse, valid = c.viewportTransform().inverted()
            self.assertTrue(valid)
            local = c.item.mapFromScene(inverse.map(screen))
            self.assertAlmostEqual(local.x(), point.x())
            self.assertAlmostEqual(local.y(), point.y())

    def test_overview_drag_click_scroll_and_rotation(self):
        c = self.canvas
        panel = c.overview_panel
        c.show_image(image(1800, 1200))
        self.assertTrue(panel.isHidden())
        c.zoom(4)
        self.app.processEvents()
        self.assertTrue(panel.isVisible())
        self.assertTrue(c.viewport().rect().contains(panel.geometry()))
        original = panel.geometry()
        self.assertFalse(panel.grab().isNull())
        start = panel.visible_box().center().toPoint()
        finish = panel.preview.bottomRight().toPoint()
        QTest.mousePress(panel, Qt.LeftButton, pos=start)
        QTest.mouseMove(panel, finish)
        QTest.mouseRelease(panel, Qt.LeftButton, pos=finish)
        for bar in (c.horizontalScrollBar(), c.verticalScrollBar()):
            self.assertEqual(bar.value(), bar.maximum())
        self.assertEqual(panel.geometry(), original)
        QTest.mouseClick(panel, Qt.LeftButton, pos=panel.preview.topLeft().toPoint())
        for bar in (c.horizontalScrollBar(), c.verticalScrollBar()):
            self.assertEqual(bar.value(), bar.minimum())
        self.assertLess((panel.visible_box().topLeft() - panel.preview.topLeft()).manhattanLength(), 1)
        c.turn_view(1)
        self.app.processEvents()
        self.assertGreater(panel.preview.height(), panel.preview.width())
        self.assertLess(c.sceneRect().left(), 0)
        QTest.mouseClick(panel, Qt.LeftButton, pos=panel.preview.topRight().toPoint())
        self.assertEqual(c.horizontalScrollBar().value(), c.horizontalScrollBar().maximum())
        self.assertEqual(c.verticalScrollBar().value(), c.verticalScrollBar().minimum())
        c.set_mode("fit")
        self.assertFalse(panel.isVisible())

    def test_portrait_and_live_overview_switch(self):
        c = self.canvas
        c.show_image(image(100, 2300))
        c.set_mode("width")
        self.assertTrue(c.overview_panel.isVisible())
        bar = c.verticalScrollBar()
        first = c.overview_panel.visible_box().top()
        bar.setValue(bar.maximum())
        self.assertGreater(c.overview_panel.visible_box().top(), first)
        c.configure_view(dict(classic=True, overview=False))
        self.assertFalse(c.overview_panel.isVisible())
        c.configure_view(dict(classic=True, overview=True))
        self.assertTrue(c.overview_panel.isVisible())
        c.show_image(image(20, 20))
        self.assertFalse(c.overview_panel.isVisible())

    def test_lock_retains_effective_scale_across_viewer_turns(self):
        with TemporaryDirectory() as temp:
            folder = Path(temp)
            for i, size in enumerate(((100, 120), (1300, 950), (44, 64))):
                Image.new("RGB", size, "red").save(folder / f"{i}.png")
            settings = QSettings(str(folder / "options.ini"), QSettings.IniFormat)
            w = main.Viewer(settings)
            try:
                w.show()
                w.open_paths([str(folder / "0.png")])
                self.app.processEvents()
                self.assertTrue(w.canvas.overview)
                self.assertFalse(w.canvas.lock_zoom)
                prefs = Preferences(w, w.config, main.DEFAULTS)
                prefs.controls["lock_zoom"].setChecked(True)
                w.apply_preferences(prefs.values())
                self.assertTrue(settings.value("options/lock_zoom", type=bool))
                self.assertTrue(w.canvas.lock_zoom)
                w.canvas.zoom(2.0)
                w.turn(1)
                self.assertEqual(w.canvas.zoom_percent(), 200)
                self.assertIn("200%", w.windowTitle())
                self.assertTrue(w.canvas.overview_panel.isVisible())
                w.apply_preferences(dict(w.config, lock_zoom=False))
                w.turn(1)
                self.assertEqual(w.canvas.zoom_percent(), 100)
                self.assertEqual(w.canvas.mode, "fit")
                self.assertFalse(w.canvas.overview_panel.isVisible())
            finally:
                w.close()
                w.deleteLater()
                self.app.sendPostedEvents(None, QEvent.DeferredDelete)

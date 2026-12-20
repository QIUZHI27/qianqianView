"""Actual Qt controls; external sound, print, and shell calls are isolated."""

import tempfile
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch

from PIL import Image
from PySide6.QtCore import QEvent, QPointF, QSettings, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMessageBox, QPushButton, QToolButton

import dialogs
import appearance
import main
import playback


class PresentationTests(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = main.create_app()

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name)
        for i, rgb in enumerate(("red", "green", "blue")):
            Image.new("RGB", (64, 48), rgb).save(root / f"{i}.png")
        self.w = w = main.Viewer(QSettings(str(root / "app.ini"), QSettings.IniFormat))
        self.addCleanup(self.cleanup)
        w.setAttribute(Qt.WA_DontShowOnScreen, True)
        w.show()
        w.open_paths([str(root / "1.png")])
        self.controls = w.playback
        w.config.update(order=0, loop=False, interval=9, effect=4)
        self.app.processEvents()

    def cleanup(self):
        self.w.dirty = False
        self.w.close()
        self.w.deleteLater()
        self.app.sendPostedEvents(None, QEvent.DeferredDelete)

    def click(self, name):
        target = self.w.findChild(QPushButton, name)
        self.assertTrue(target and target.isVisible() and target.isEnabled(), name)
        QTest.mouseClick(target, Qt.LeftButton)
        self.app.processEvents()

    def test_viewer_bar_routes_and_wheel(self):
        w = self.w
        self.click("viewSize")
        self.assertEqual(w.canvas.mode, "actual")
        self.click("viewSize")
        self.assertEqual(w.canvas.mode, "fit")
        self.click("viewRotateL")
        self.assertEqual(w.image.size, (48, 64))
        self.click("viewRotateR")
        self.assertEqual(w.image.size, (64, 48))
        with patch.object(w, "batch") as route:
            self.click("viewPrint")
            route.assert_called_once_with("print")
        with patch.object(playback, "_choose", side_effect=lambda _a, _b, _c, cb: cb(2)):
            self.click("viewWheel")
        self.assertEqual(w.canvas.wheel, 2)
        self.assertEqual(w.settings.value("options/wheel", type=int), 2)

    def move_pointer(self, y, x=None):
        vp = self.w.canvas.viewport()
        pos = QPointF(vp.width() / 2 if x is None else x, y)
        event = QMouseEvent(QEvent.MouseMove, pos, vp.mapToGlobal(pos),
                            Qt.NoButton, Qt.NoButton, Qt.NoModifier)
        self.app.sendEvent(vp, event)
        self.app.processEvents()

    def test_classic_toolbar_hides_without_resizing_image(self):
        w, p = self.w, self.controls
        w.apply_preferences(dict(w.config, classic=True, thumbs=False))
        self.app.processEvents()
        self.assertTrue(w.toolbar.isVisible() and p.idle.isActive())
        self.assertEqual((p.layout.indexOf(w.toolbar), p.layout.indexOf(w.strip)), (-1, -1))
        self.assertEqual(w.toolbar.geometry().bottom(), w.reader.rect().bottom())
        self.assertFalse(w.strip.isVisible())
        original = (w.canvas.geometry(), w.canvas.viewportTransform())
        with patch.object(w.toolbar, "underMouse", return_value=False):
            interval = p.idle.interval()
            p.idle.start(20)
            QTest.qWait(70)
            p.idle.setInterval(interval)
        self.assertFalse(w.toolbar.isVisible())
        self.move_pointer(80)
        self.assertFalse(w.toolbar.isVisible())
        self.move_pointer(w.canvas.viewport().height() - 3)
        self.assertTrue(w.toolbar.isVisible())
        self.assertEqual((w.canvas.geometry(), w.canvas.viewportTransform()), original)
        w.manage()
        w.back()
        self.assertTrue(w.toolbar.isVisible() and p.idle.isActive())

    def test_edge_buttons_follow_pointer_and_do_not_cover_dark_mode(self):
        w, p = self.w, self.controls
        self.move_pointer(100, 10)
        for b in p.edge_buttons:
            self.assertTrue(b.isVisible())
            self.assertTrue(w.reader.rect().contains(b.geometry()))
            self.assertAlmostEqual(b.geometry().center().y(), w.reader.rect().center().y(), delta=1)
        self.click("edgeNext")
        self.assertEqual(w.idx, 2)
        self.click("edgePrev")
        self.assertEqual(w.idx, 1)
        self.move_pointer(100)
        self.assertFalse(any(b.isVisible() for b in p.edge_buttons))
        self.move_pointer(120, 5)
        w.slideshow()
        self.assertFalse(any(b.isVisible() for b in p.edge_buttons))
        w.full()
        self.assertTrue(all(b.isVisible() for b in p.edge_buttons))
        appearance.change(w, False, 0)
        self.move_pointer(100, 10)
        self.assertFalse(any(b.isVisible() for b in p.edge_buttons))

    def test_slide_corner_close_and_pause_feedback(self):
        w, p = self.w, self.controls
        w.slideshow()
        self.app.processEvents()
        self.assertEqual(p.close_show.geometry().topRight(), w.reader.rect().topRight())
        self.assertFalse(p.feedback.isVisible())
        QTest.keyClick(w.canvas, Qt.Key_Space)
        self.assertTrue(p.feedback.isVisible())
        self.assertEqual(p.feedback.geometry().center(), w.reader.rect().center())
        QTest.keyClick(w.canvas, Qt.Key_Space)
        self.assertFalse(p.feedback.isVisible())
        self.click("slideClose")
        self.assertFalse(w.isFullScreen() or p.presenting or w.slide.isActive())
        self.assertFalse(p.close_show.isVisible() or p.feedback.isVisible())

    def test_classic_thumbnail_hover_and_theme_restore(self):
        w, p = self.w, self.controls
        w.apply_preferences(dict(w.config, classic=True, thumbs=True))
        self.app.processEvents()
        self.assertTrue(w.strip.isVisible())
        self.assertLess(w.strip.geometry().bottom(), w.toolbar.y())
        self.assertTrue(w.reader.rect().contains(w.strip.geometry()))
        old = w.canvas.geometry()
        with patch.object(w.strip, "underMouse", return_value=True):
            p.conceal()
            self.assertTrue(w.toolbar.isVisible() and w.strip.isVisible())
        with (patch.object(w.strip, "underMouse", return_value=False),
              patch.object(w.toolbar, "underMouse", return_value=False)):
            p.conceal()
        self.assertFalse(w.toolbar.isVisible() or w.strip.isVisible())
        w.turn(1)
        self.assertFalse(w.strip.isVisible())
        self.move_pointer(w.canvas.viewport().height() - 4)
        w.load_thumbs()
        self.assertTrue(w.strip.isVisible())
        self.assertEqual(w.strip.currentRow(), w.idx)
        self.assertFalse(w.strip.item(w.idx).icon().isNull())
        self.assertEqual(old, w.canvas.geometry())
        w.toggle_strip()
        self.assertFalse(w.strip.isVisible())
        w.toggle_strip()
        self.assertTrue(w.strip.isVisible())
        w.full()
        self.assertFalse(w.strip.isVisible())
        w.full()
        self.assertTrue(w.strip.isVisible())
        appearance.change(w, False, 0)
        self.assertFalse(p.classic_overlay or p.idle.isActive())
        self.assertGreaterEqual(p.layout.indexOf(w.strip), 0)
        self.assertGreater(p.layout.indexOf(w.toolbar), p.layout.indexOf(w.strip))
        p.conceal()
        self.assertTrue(w.toolbar.isVisible() and w.strip.isVisible())
        appearance.change(w, True, 0)
        self.assertTrue(p.classic_overlay and p.idle.isActive())
        self.assertEqual(p.layout.indexOf(w.toolbar), -1)

    def test_classic_essentials_and_more(self):
        w = self.w
        self.assertEqual([b.objectName() for b in w.toolbar.findChildren(QPushButton) if b.isVisible()], [
            "viewInfo", "viewWheel", "viewSize", "viewZoomIn", "viewZoomOut",
            "viewPrev", "viewNext", "viewRotateL", "viewRotateR", "viewDelete",
            "viewPrint", "viewMore", "viewFavorite", "viewManage",
        ])
        self.assertTrue(w.position.isHidden())
        self.click("viewZoomIn")
        self.assertEqual(w.canvas.zoom_percent(), 110)
        self.click("viewZoomOut")
        self.assertEqual(w.canvas.zoom_percent(), 100)
        with patch.object(playback, "_popup") as popup:
            self.click("viewMore")
            menu = popup.call_args.args[1]
            extras = next(a.menu() for a in menu.actions() if a.text() == "其他操作")
            actions = {a.text(): a for a in extras.actions()}
            self.assertIn("裁剪…", actions)
            self.assertIn("全屏", actions)
            self.assertIn("在资源管理器中定位", actions)

    def more_controls(self):
        with patch.object(playback, "_popup") as popup:
            self.click("viewMore")
        menu = popup.call_args.args[1]
        menu.setAttribute(Qt.WA_DontShowOnScreen)
        menu.show()
        self.app.processEvents()
        self.addCleanup(menu.close)
        options = {b.property("option"): b for b in menu.findChildren(QPushButton, "moreSwitch")}
        tools = {b.text(): b for b in menu.findChildren(QToolButton)}
        return menu, options, tools

    def test_more_switches_and_zoom_lock_across_files(self):
        w = self.w
        menu, opts, _ = self.more_controls()
        self.assertEqual({k: b.isChecked() for k, b in opts.items()},
                         {"thumbs": False, "lock_zoom": False, "overview": True})
        w.canvas.zoom(64)
        self.app.processEvents()
        self.assertTrue(w.canvas.overview_panel.isVisible())
        for b in opts.values():
            self.assertTrue(b.isVisible())
            QTest.mouseClick(b, Qt.LeftButton)
        self.app.processEvents()
        self.assertTrue(menu.isVisible())
        self.assertTrue(w.strip.isVisible())
        self.assertFalse(w.canvas.overview_panel.isVisible())
        for k, v in {"thumbs": True, "lock_zoom": True, "overview": False}.items():
            self.assertEqual(w.config[k], v)
            self.assertEqual(w.settings.value("options/" + k, type=bool), v)
        menu.close()
        w.turn(1)
        self.assertEqual(w.canvas.zoom_percent(), 6400)
        menu, opts, _ = self.more_controls()
        self.assertTrue(opts["lock_zoom"].isChecked())
        opts["lock_zoom"].click()
        opts["thumbs"].click()
        menu.close()
        self.assertFalse(w.strip.isVisible())
        w.turn(-1)
        self.assertEqual(w.canvas.mode, "fit")

    def test_more_tools_and_dark_menu(self):
        w = self.w
        for label, name in (("修改尺寸", "edit"), ("截屏", "capture"),
                            ("幻灯片", "slideshow"), ("设置", "preferences")):
            with self.subTest(label=label), patch.object(w, name) as handler:
                menu, _, tools = self.more_controls()
                self.assertEqual(list(tools), ["修改尺寸", "截屏", "幻灯片", "设置"])
                QTest.mouseClick(tools[label], Qt.LeftButton)
                self.assertFalse(menu.isVisible())
                if name == "edit":
                    handler.assert_called_once_with("resize")
                else:
                    handler.assert_called_once_with()
        appearance.change(w, False, 0)
        with patch.object(playback, "_popup") as popup:
            self.click("viewMore")
        buttons = {a.text(): a for a in popup.call_args.args[1].actions()}
        self.assertIn("播放幻灯片", buttons)
        buttons["缩略图"].trigger()
        self.assertTrue(w.strip.isVisible() and w.config["thumbs"])

    def test_transparent_full_only_masks_the_reader(self):
        from PySide6.QtCore import QPoint
        w = self.w
        w.full()
        self.app.processEvents()
        self.assertTrue(w.mask().isEmpty())
        w.apply_preferences(dict(w.config, transparent_full=True))
        self.app.processEvents()
        w.playback.update_mask()
        self.assertTrue(w.mask().contains(w.canvas.mapTo(w, w.canvas.rect().center())))
        self.assertTrue(w.mask().contains(w.toolbar.mapTo(w, w.toolbar.rect().center())))
        self.assertFalse(w.mask().contains(QPoint(4, 4)))
        initial = w.mask().boundingRect().top()
        w.canvas.zoom(2.0)
        self.app.processEvents()
        self.assertLess(w.mask().boundingRect().top(), initial)
        w.slideshow()
        self.app.processEvents()
        self.assertTrue(w.mask().isEmpty())
        w.full()
        self.assertTrue(w.mask().isEmpty())

    def test_window_fullscreen_and_toolbar_return(self):
        w = self.w
        p = self.controls
        appearance.change(w, False, 0)
        playback.recolor(w, "#324A60")
        self.click("viewFull")
        self.assertTrue(w.isFullScreen())
        self.assertFalse(w.header.isVisible())
        self.assertTrue(p.floating)
        self.assertEqual(p.layout.indexOf(w.toolbar), -1)
        self.assertTrue(w.reader.rect().contains(w.toolbar.geometry()))
        self.click("viewManage")
        self.assertFalse(w.isFullScreen())
        self.assertEqual(w.stacked.currentWidget(), w.manager)
        self.assertGreaterEqual(p.layout.indexOf(w.toolbar), 0)
        w.back()
        self.assertTrue(w.toolbar.isVisible())
        self.assertEqual(p.foreground, "#324A60")

    def test_pause_and_manual_step_suspends_countdown(self):
        w = self.w
        appearance.change(w, False, 0)
        self.click("viewPlay")
        p = self.controls
        self.assertTrue(p.bar.isVisible() and not w.toolbar.isVisible())
        self.assertEqual(p.page.text(), "2 / 3")
        self.click("slideToggle")
        self.assertTrue(p.presenting)
        self.assertFalse(w.slide.isActive())
        self.click("slideNext")
        self.assertEqual((w.idx, p.page.text()), (2, "3 / 3"))
        self.click("slideNext")
        self.assertEqual(w.idx, 2)
        self.click("slidePrev")
        self.assertFalse(w.slide.isActive())
        self.click("slideMore")
        self.assertEqual((w.config["interval"], w.slide.interval()), (10, 10000))
        self.assertFalse(w.slide.isActive())
        self.click("slideToggle")
        self.assertTrue(w.slide.isActive())
        self.click("slideExit")
        self.assertFalse(w.slide.isActive() or w.isFullScreen() or p.presenting)
        self.assertTrue(w.toolbar.isVisible() and not p.bar.isVisible())

    def test_keyboard_and_stop_while_paused(self):
        w = self.w
        w.slideshow()
        self.app.processEvents()
        QTest.keyClick(w.canvas, Qt.Key_Space)
        self.assertFalse(w.slide.isActive())
        QTest.keyClick(w.canvas, Qt.Key_Left)
        self.assertEqual(w.idx, 0)
        QTest.keyClick(w.canvas, Qt.Key_Right)
        self.assertEqual(w.idx, 1)
        self.assertFalse(w.slide.isActive())
        w.slideshow()
        self.assertFalse(self.controls.presenting)
        self.assertTrue(w.isFullScreen())
        w.full()
        self.assertTrue(w.header.isVisible())

    def test_limits_and_live_settings(self):
        w = self.w
        w.slideshow()
        self.app.processEvents()
        p = self.controls
        p.seconds.setValue(1)
        self.click("slideLess")
        self.assertEqual(w.slide.interval(), 1000)
        p.seconds.setValue(120)
        self.click("slideMore")
        self.assertEqual(w.slide.interval(), 120000)
        self.assertEqual(w.settings.value("options/interval", type=int), 120)
        p.effects.setCurrentIndex(6)
        self.assertEqual(w.config["effect"], 6)
        self.assertEqual(w.settings.value("options/effect", type=int), 6)
        with patch.object(playback, "_popup") as popup:
            self.click("slideSettings")
            menu = popup.call_args.args[1]
            menu.actions()[1].trigger()
            self.assertEqual(w.config["order"], 1)
            menu.actions()[4].trigger()
            self.assertTrue(w.config["loop"])
        w.slide_step()
        self.assertEqual(w.idx, 0)

    def test_audio_lifecycle_and_per_window_volume(self):
        w = self.w
        p = self.controls
        with patch.object(dialogs, "music") as audio:
            w.config["music"] = "sample.wav"
            w.slideshow()
            self.app.processEvents()
            audio.assert_called_once_with("sample.wav", volume=75, device=p.device)
            self.click("slideMute")
            audio.assert_called_with(command="volume", volume=0, device=p.device)
            self.assertTrue(w.settings.value("playback/muted", type=bool))
            p.volume.setValue(29)
            self.assertFalse(p.mute.isChecked())
            audio.assert_called_with(command="volume", volume=29, device=p.device)
            self.click("slideToggle")
            self.assertEqual(audio.call_args.kwargs["command"], "pause")
            self.click("slideToggle")
            self.assertEqual(audio.call_args.kwargs["command"], "resume")
            p.change_music("")
            audio.assert_called_with("", volume=29, device=p.device)
            self.assertFalse(p.has_music)
            p.change_music("other.mp3")
            self.click("slideToggle")
            w.stop_slides()
            audio.assert_called_with(device=p.device)
            self.assertFalse(p.has_music or p.presenting)

    def test_animated_controls_return_after_natural_end(self):
        w = self.w
        root = Path(w.path).parent
        movie = root / "last.gif"
        Image.new("RGB", (30, 20), "red").save(
            movie,
            save_all=True,
            append_images=[Image.new("RGB", (30, 20), "blue")],
            duration=500,
            loop=0,
        )
        w.open_paths([str(root / "1.png"), str(movie)])
        w.slideshow()
        w.slide_step()
        self.assertFalse(w.framebar.isVisible())
        w.slide_step()
        self.assertFalse(w.slide.isActive() or self.controls.presenting)
        self.assertTrue(w.framebar.isVisible())

    def test_overlay_geometry_and_audio_zero(self):
        w = self.w
        w.slideshow()
        self.app.processEvents()
        p = self.controls
        self.assertTrue(w.reader.rect().contains(p.bar.geometry()))
        self.assertEqual(p.bar.size().toTuple(), (min(w.reader.width(), 698), 40))
        QApplication.sendEvent(p.mute, QEvent(QEvent.Enter))
        self.assertTrue(p.panel.isVisible())
        self.assertEqual(p.volume.orientation(), Qt.Vertical)
        self.assertLess(p.panel.geometry().bottom(), p.bar.y())
        self.click("slideMutePopup")
        self.assertTrue(p.mute.isChecked())
        p.volume.setValue(0)
        self.click("slideMute")
        self.assertGreater(p.volume.value(), 0)
        self.assertFalse(p.mute.isChecked())
        p.toggle_pause()
        p.conceal()
        self.assertTrue(p.bar.isVisible())

    def test_no_audio_on_invalid_selection(self):
        with (
            patch.object(dialogs, "music", side_effect=[OSError("bad audio"), None]) as audio,
            patch.object(QMessageBox, "warning") as warning,
        ):
            self.w.config["music"] = "missing.wav"
            self.w.slideshow()
            warning.assert_called_once()
            self.assertEqual(audio.call_count, 2)
            self.assertTrue(self.w.slide.isActive())
            self.assertFalse(self.controls.has_music)
        with self.assertRaises(ValueError):
            dialogs.music("x", device='bad " alias')

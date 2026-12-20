"""Check the classic multiframe transport without files, dialogs or a desktop."""

from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock

from PySide6.QtCore import QEvent, Qt, QTimer
from PySide6.QtWidgets import QApplication, QFrame, QLabel, QPushButton, QSlider, QWidget

from framecontrols import FrameControls


class Viewer:
    def __init__(self):
        self.reader = QWidget()
        self.reader.setAttribute(Qt.WA_DontShowOnScreen)
        self.reader.resize(930, 680)
        self.photo = SimpleNamespace(frames=3, index=0, animated=True)
        self.config = dict(framebar=True, classic=True)
        self.playback = SimpleNamespace(presenting=False)
        self.dirty = self.full = False
        self.framebar = QFrame(self.reader)
        self.frame_btn = QPushButton(self.framebar)
        self.frame_label = QLabel(self.framebar)
        self.slider = QSlider(Qt.Horizontal, self.framebar)
        self.frames = QTimer(self.reader, singleShot=True, interval=60000)
        self.save = Mock(side_effect=lambda **kwargs: self.pause())
        self.export_frames = Mock(side_effect=self.pause)
        self.seek_frame = Mock(side_effect=self.seek)
        self.slider.valueChanged.connect(self.seek_frame)
        self.overlay = FrameControls(self)

    def isFullScreen(self):
        return self.full

    def pause(self):
        self.frames.stop()
        self.overlay.playing_changed()

    def play_frames(self):
        if self.frames.isActive():
            self.frames.stop()
        else:
            self.frames.start()
        self.overlay.sync()

    def seek(self, index):
        self.photo.index = index
        self.overlay.position_changed()


class FrameControlTests(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.w = Viewer()
        self.c = self.w.overlay
        self.w.reader.show()
        self.c.sync()
        self.app.processEvents()

    def tearDown(self):
        self.w.reader.deleteLater()
        self.app.sendPostedEvents(None, QEvent.DeferredDelete)

    def test_floating_and_centered_after_resize(self):
        w, c = self.w, self.c
        self.assertTrue(c.isVisible())
        self.assertFalse(w.framebar.isVisible())
        self.assertEqual(c.count.text(), "1 / 3")
        self.assertTrue(all(b.isVisible() and not b.icon().isNull() for b in
                            (c.previous, c.toggle, c.next, c.current, c.all_frames)))
        for width, height in ((930, 680), (600, 320)):
            w.reader.resize(width, height)
            self.app.processEvents()
            self.assertTrue(w.reader.rect().contains(c.geometry()))
            self.assertLessEqual(abs(c.geometry().center().x() - w.reader.rect().center().x()), 1)
            self.assertLess(c.y(), height // 4)

    def test_steps_pause_and_wrap_without_slider_recursion(self):
        w, c = self.w, self.c
        c.toggle.click()
        self.assertTrue(w.frames.isActive())
        self.assertEqual(c.toggle.accessibleName(), "暂停")
        c.previous.click()
        self.assertFalse(w.frames.isActive())
        self.assertEqual(c.toggle.accessibleName(), "播放")
        w.seek_frame.assert_called_once_with(2)
        self.assertEqual((w.slider.value(), w.slider.maximum()), (2, 2))
        self.assertEqual(c.count.text(), "3 / 3")
        self.assertEqual(w.frame_label.text(), c.count.text())
        c.next.click()
        self.assertEqual(w.photo.index, 0)
        self.assertEqual(w.seek_frame.call_count, 2)
        c.toggle.click()
        c.toggle.click()
        self.assertFalse(w.frames.isActive())

    def test_timer_tick_does_not_flicker_playback_state(self):
        w, c = self.w, self.c
        c.toggle.click()
        w.frames.stop()  # single-shot timeout, before the caller restarts it
        w.seek(1)
        self.assertEqual(c.count.text(), "2 / 3")
        self.assertEqual(c.toggle.accessibleName(), "暂停")
        w.seek_frame.assert_not_called()

    def test_non_animated_pages_never_start_timer(self):
        w, c = self.w, self.c
        width = c.width()
        w.photo.animated = False
        c.sync()
        self.assertTrue(c.isVisible())
        self.assertFalse(c.toggle.isVisible())
        self.assertLess(c.width(), width)
        c.toggle.click()
        c.next.click()
        self.assertFalse(w.frames.isActive())
        self.assertEqual(c.count.text(), "2 / 3")
        self.assertTrue(c.current.isVisible() and c.all_frames.isVisible())
        w.full = True
        c.sync()
        self.assertFalse(c.isVisible())
        self.assertTrue(w.framebar.isVisible())
        self.assertFalse(w.frame_btn.isVisible())

    def test_legacy_and_fullscreen_share_state(self):
        w, c = self.w, self.c
        for classic, full in ((False, False), (True, True), (False, True)):
            w.config["classic"] = classic
            w.full = full
            c.sync()
            self.assertFalse(c.isVisible())
            self.assertTrue(w.framebar.isVisible() and w.frame_btn.isVisible())
        w.slider.setValue(1)
        w.full = False
        w.config["classic"] = True
        c.sync()
        self.assertTrue(c.isVisible())
        self.assertEqual(c.count.text(), "2 / 3")
        w.seek_frame.assert_called_once_with(1)

    def test_exports_reuse_viewer_actions_and_keep_selected_frame(self):
        w, c = self.w, self.c
        c.next.click()
        c.toggle.click()
        c.current.click()
        w.save.assert_called_once_with(open_output=False)
        w.export_frames.assert_not_called()
        self.assertFalse(w.frames.isActive())
        c.all_frames.click()
        w.export_frames.assert_called_once_with()
        self.assertEqual(w.photo.index, 1)

    def test_unavailable_controls_are_inert(self):
        w, c = self.w, self.c
        for obj, attr, disabled in (
            (w, "dirty", True), (w.playback, "presenting", True),
            (w.photo, "frames", 1), (w, "photo", None), (w, "config", dict(framebar=False)),
        ):
            old = getattr(obj, attr)
            setattr(obj, attr, disabled)
            c.sync()
            self.assertFalse(c.isVisible() or w.framebar.isVisible())
            for b in (c.previous, c.toggle, c.next, c.current, c.all_frames):
                b.click()
            self.assertFalse(w.frames.isActive())
            setattr(obj, attr, old)
        w.save.assert_not_called()
        w.export_frames.assert_not_called()
        w.seek_frame.assert_not_called()


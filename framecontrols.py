"""Classic viewer frame transport. The viewer owns the decoder and its timer."""

from PySide6.QtCore import QEvent, QSignalBlocker, QSize, Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QFrame,
    QGraphicsDropShadowEffect,
    QHBoxLayout,
    QLabel,
    QVBoxLayout,
    QWidget,
)

from widgets import PATHS, button, icon

PATHS.setdefault(
    "saveFrames",
    "M2 7V3h14l3 3v1M7 3v4M6 8h12l4 4v10H6ZM10 8v5h7V8M10 22v-5h8v5",
)
STYLE = """
QFrame#frameTools {background:rgba(255,255,255,244);border:1px solid #d7dfe6;border-radius:14px}
QFrame#frameTools QPushButton {background:transparent;border:none;padding:0;border-radius:10px}
QFrame#frameTools QPushButton:hover {background:#deedfc}
QFrame#frameTools QPushButton:pressed {background:#bddcfa}
QLabel#frameCount {color:#42586a;background:rgba(255,255,255,216);font-size:12px;
                   padding:1px 7px;border-radius:9px}
"""
FG = "#4e5d68"


class FrameControls(QWidget):
    """Float above the reader without changing the size of the image viewport."""

    def __init__(self, viewer):
        super().__init__(viewer.reader)
        self.w = viewer
        self.setObjectName("floatingFrames")
        self.setStyleSheet(STYLE)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(7, 6, 7, 2)
        outer.setSpacing(7)
        self.tools = tools = QFrame()
        tools.setObjectName("frameTools")
        outer.addWidget(tools, 0, Qt.AlignHCenter)
        shadow = QGraphicsDropShadowEffect(tools)
        shadow.setColor(QColor(30, 53, 71, 45))
        shadow.setBlurRadius(10)
        shadow.setOffset(0, 2)
        tools.setGraphicsEffect(shadow)
        row = QHBoxLayout(tools)
        row.setContentsMargins(9, 2, 9, 2)
        row.setSpacing(1)

        def control(name, glyph, tip, callback):
            b = button("", callback, tip=tip)
            b.setObjectName(name)
            b.setFixedSize(25, 24)
            b.setIconSize(QSize(17, 17))
            b.setIcon(icon(glyph, FG))
            row.addWidget(b)
            return b

        self.previous = control("framePrev", "left", "上一帧", lambda: self.step(-1))
        self.toggle = control("framePlay", "play", "播放", self.play)
        self.next = control("frameNext", "right", "下一帧", lambda: self.step(1))
        self.current = control("frameSave", "save", "另存当前帧", lambda: self.export(False))
        self.all_frames = control("frameSaveAll", "saveFrames", "另存全部帧", lambda: self.export(True))
        self.count = QLabel()
        self.count.setObjectName("frameCount")
        self.count.setAlignment(Qt.AlignCenter)
        self.count.setFixedHeight(20)
        outer.addWidget(self.count, 0, Qt.AlignHCenter)
        self.hide()
        viewer.reader.installEventFilter(self)

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Resize and not self.isHidden():
            self.place()
        return False

    def place(self):
        reader = self.parentWidget()
        x = (reader.width() - self.width()) // 2
        y = min(54, reader.height() // 15, reader.height() - self.height())
        self.move(max(0, x), max(0, y))

    def available(self):
        w = self.w
        return bool(
            w.photo and w.photo.frames > 1 and not w.dirty
            and w.config["framebar"] and not w.playback.presenting
        )

    def sync(self):
        w = self.w
        enabled = self.available()
        floating = enabled and w.config["classic"] and not w.isFullScreen()
        w.framebar.setVisible(enabled and not floating)
        animated = bool(w.photo and w.photo.animated)
        self.toggle.setVisible(animated)
        w.frame_btn.setVisible(animated)
        self.playing_changed()
        self.position_changed()
        self.setVisible(floating)
        if floating:
            # The inner row must recalculate its width after switching GIF ↔ TIFF.
            self.tools.layout().activate()
            self.layout().invalidate()
            self.adjustSize()
            self.place()
            self.raise_()

    def playing_changed(self):
        running = self.w.frames.isActive()
        title = "暂停" if running else "播放"
        self.w.frame_btn.setText(title)
        self.toggle.setToolTip(title + "  空格")
        self.toggle.setAccessibleName(title)
        self.toggle.setIcon(icon("pause" if running else "play", FG))

    def position_changed(self):
        # A single-shot animation timer is inactive inside its timeout handler.
        # Only update the position here, never the play/pause indicator.
        w = self.w
        frames = w.photo.frames if w.photo else 1
        index = w.photo.index if w.photo else 0
        with QSignalBlocker(w.slider):
            if w.slider.maximum() != frames - 1:
                w.slider.setRange(0, frames - 1)
            w.slider.setValue(index)
        label = f"{index + 1} / {frames}"
        w.frame_label.setText(label)
        self.count.setText(label)
        self.count.setAccessibleName(f"第 {index + 1} 帧，共 {frames} 帧")

    def step(self, delta):
        if not self.available():
            return
        w = self.w
        w.pause()
        w.seek_frame((w.photo.index + delta) % w.photo.frames)

    def play(self):
        if self.available() and self.w.photo.animated:
            self.w.play_frames()

    def export(self, all_frames):
        if not self.available():
            return
        # Both viewer actions pause first, including when the user cancels.
        if all_frames:
            self.w.export_frames()
        else:
            self.w.save(open_output=False)


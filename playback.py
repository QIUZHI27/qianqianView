"""Viewer and slide-show transport controls. Keeps media state per window."""

from pathlib import Path
from functools import partial

from PySide6.QtCore import QEvent, QObject, QPoint, QSize, Qt, QTimer, QSignalBlocker
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLayout,
    QMenu,
    QMessageBox,
    QPushButton,
    QSlider,
    QSpacerItem,
    QSpinBox,
    QToolButton,
    QVBoxLayout,
    QWidget,
    QWidgetAction,
)

import dialogs
from widgets import PATHS, button, icon

PATHS.update(
    {
        "wheel": "M5 9a7 7 0 0 1 14 0v6a7 7 0 0 1-14 0ZM12 6v4",
        "previousRotation": "M5 3v6h6M5 9a8 8 0 1 1 0 7",
        "printer": "M6 9V3h12v6M6 17H3V9h18v8h-3M6 14h12v7H6ZM16 11.5h1",
        "more": "M4 12h1M11.5 12h1M19 12h1",
        "sound": "M3 9h4l6-5v16l-6-5H3ZM16 9a4 4 0 0 1 0 6M18 6a8 8 0 0 1 0 12",
        "mute": "M3 9h4l6-5v16l-6-5H3ZM16 10l5 5M16 15l5-5",
        "music": "M9 17V6l11-3v12M9 17a3 3 0 1 1-1-2M20 15a3 3 0 1 1-1-2",
        "actual": "M2 19h20M4 7l2-2v10M16 7l2-2v10M12 8v.2M12 13v.2",
        "lensPlus": "M10 2a8 8 0 1 0 .01 0M16 16l6 6M6 10h8M10 6v8",
        "lensMinus": "M10 2a8 8 0 1 0 .01 0M16 16l6 6M6 10h8",
        "roundLeft": "M12 2a10 10 0 1 0 .01 0M14 8l-4 4 4 4",
        "roundRight": "M12 2a10 10 0 1 0 .01 0M10 8l4 4-4 4",
        "roundMore": "M12 2a10 10 0 1 0 .01 0M8 14l4-4 4 4",
        "heart": "M12 21 3.6 12A5.6 5.6 0 0 1 12 4.8 5.6 5.6 0 0 1 20.4 12Z",
        "folder": "M2 5h8l2 3h10v12H2ZM2 11h20",
        "resizeImage": "M21 10V4H3v16h7M13 13l8 8m0-6v6h-6",
        "scissors": "M5 14a3 3 0 1 0 .01 0M19 14a3 3 0 1 0 .01 0M7 15L19 3M17 15L5 3",
        "settingsGear": "M12 8a4 4 0 1 0 .01 0M12 1v3M12 20v3M1 12h3M20 12h3M4 4l2 2M18 18l2 2M4 20l2-2M18 6l2-2M12 4a8 8 0 1 0 .01 0",
    }
)
EFFECTS = ("淡出", "推入", "扫描", "随机效果", "无效果", "飞入", "马赛克")
WHEEL = ("滚轮缩放", "滚轮翻页", "滚动长图并翻页", "禁用滚轮")
ORDER = ("顺序", "倒序", "随机")
DARK_FG = "#e6ebef"
CLASSIC_ICONS = {
    "plus": "lensPlus", "minus": "lensMinus", "left": "roundLeft",
    "right": "roundRight", "more": "roundMore", "star": "heart", "grid": "folder",
}
CLASSIC_STYLE = """
QFrame#bar {border:0}
QFrame#bar QPushButton {padding:0; border:0}
"""
CLASSIC_SLIDES = """
QFrame#slideBar {background:#262626; border:0; border-radius:0}
QFrame#slideBar QSpinBox, QFrame#slideBar QComboBox {
    border:0; background:transparent; padding:3px }
QPushButton#slidePrev,QPushButton#slideNext,QPushButton#slideToggle {
    padding:2px; border:1px solid #d8d8d8; border-radius:15px }
"""
MORE_STYLE = """
QMenu {background:#fdfdfd; color:#293441; padding:5px 0; border:1px solid #cbd2da}
QMenu::item {padding:7px 16px}
QMenu::item:selected {background:#edf3fa}
QPushButton#moreSwitch, QToolButton {padding:0;border:0;background:transparent;color:#283442}
QPushButton#moreSwitch:hover, QToolButton:hover,
QPushButton#moreSwitch:focus, QToolButton:focus {background:#eef2f6}
QLabel {background:transparent; color:#263543}
QLabel#moreHint {font-size:12px;color:#64727f}
QFrame#quickTools {border-top:1px solid #e0e5ea}
"""
MORE_OPTIONS = (
    ("lock_zoom", "锁定缩放比", "翻页时，保持查看图片比例"),
    ("thumbs", "缩略图", "小图展示当前目录下的图片"),
    ("overview", "鸟瞰图", "看大图时快速定位图片查看区域"),
)
FLOAT_STYLE = """
QFrame#slideBar, QFrame#bar, QFrame#slideVolumePanel {
 background: #262626; border: 1px solid #414141; border-radius: 9px; }
QLabel { color: #e5e9ee; background: transparent; }
QPushButton { color: #e5e9ee; border: 0; background: transparent; padding: 5px; border-radius: 5px; }
QPushButton:hover { background: #41454a; }
QPushButton:pressed, QPushButton:checked { background: #315552; }
QComboBox,QSpinBox { color: #eff5f9; background: #191b1f; border: 1px solid #464c54; padding: 4px; }
QComboBox QAbstractItemView { color: #eff5f9; background: #24282e; selection-background-color: #315552; }
QSlider::groove:vertical { background: #50575a; width: 4px; border-radius: 2px; }
QSlider::add-page:vertical { background: #70d8c1; border-radius: 2px; }
QSlider::handle:vertical { background: #daf4ed; height: 12px; margin: 0 -4px; border-radius: 6px; }
"""


def recolor(window, fg):
    """Apply the active viewer skin; floating controls keep their own contrast."""
    panel = getattr(window, "playback", None)
    if panel is not None:
        panel.foreground = fg
        panel.apply_layout()
        panel.paint_icons()


def _row(parent, name):
    frame = QFrame(parent)
    frame.setObjectName(name)
    line = QHBoxLayout(frame)
    line.setSizeConstraint(QLayout.SetNoConstraint)
    line.setContentsMargins(9, 2, 9, 2)
    line.setSpacing(3)
    frame.setFixedHeight(40)
    return frame, line


def _item(line, name, callback, label, symbol=None, text=""):
    b = button(text, callback, symbol, label)
    b.setObjectName(name)
    b.setAccessibleName(label)
    if symbol:
        b.setFixedSize(32, 32)
        b.setProperty("viewerSymbol", symbol)
    line.addWidget(b)
    return b


def _choose(anchor, labels, current, callback):
    menu = QMenu(anchor)
    for index, label in enumerate(labels):
        a = menu.addAction(label)
        a.setCheckable(True)
        a.setChecked(index == current)
        a.triggered.connect(lambda checked=False, n=index: callback(n))
    _popup(anchor, menu)


def _popup(anchor, menu):
    menu.setAttribute(Qt.WA_DeleteOnClose)
    menu.popup(anchor.mapToGlobal(QPoint(0, -menu.sizeHint().height() - 4)))


class _MoreSwitch(QPushButton):
    def __init__(self, key, label, hint, checked):
        super().__init__()
        self.setObjectName("moreSwitch")
        self.setProperty("option", key)
        self.setAccessibleName(label)
        self.setAccessibleDescription(hint)
        self.setCursor(Qt.PointingHandCursor)
        self.setCheckable(True)
        row = QHBoxLayout(self)
        row.setContentsMargins(15, 5, 15, 5)
        labels = QVBoxLayout()
        labels.setSpacing(1)
        row.addLayout(labels, 1)
        for title, name in ((label, "moreTitle"), (hint, "moreHint")):
            text = QLabel(title)
            text.setObjectName(name)
            text.setAttribute(Qt.WA_TransparentForMouseEvents)
            labels.addWidget(text)
        self.track = QFrame()
        self.track.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.track.setFixedSize(34, 17)
        row.addWidget(self.track)
        self.handle = QFrame(self.track)
        self.handle.setFixedSize(15, 15)
        self.handle.setStyleSheet("background:white;border-radius:7px")
        self.setMinimumHeight(max(51, row.sizeHint().height()))
        self.setChecked(checked)
        self._update_track(checked)
        self.toggled.connect(self._update_track)

    def _update_track(self, checked):
        self.track.setStyleSheet("background:" + ("#458bf5" if checked else "#b8bec4") + ";border-radius:8px")
        self.handle.move(18 if checked else 1, 1)


class Playback(QObject):
    def __init__(self, viewer, layout):
        super().__init__(viewer)
        self.w = viewer
        self.layout = layout
        self.foreground = "#c3d2dc"
        self.presenting = False
        self.floating = False
        self.classic_overlay = False
        self.thumbs_enabled = viewer.config["thumbs"]
        self.device = f"slideshow{id(self):x}"
        self.has_music = False
        self.idle = QTimer(self, singleShot=True, interval=2300)
        self.idle.timeout.connect(self.conceal)
        self.mask_timer = QTimer(self, singleShot=True, interval=0)
        self.mask_timer.timeout.connect(self.update_mask)
        viewer.stacked.currentChanged.connect(self.page_changed)
        viewer.canvas.zoomed.connect(lambda _: self.schedule_mask())
        for bar in (viewer.canvas.horizontalScrollBar(), viewer.canvas.verticalScrollBar()):
            bar.valueChanged.connect(lambda _: self.schedule_mask())
        self._viewer_bar()
        self._slide_bar()
        self._overlays()
        self.w.canvas.viewport().setMouseTracking(True)
        for target in (self.w.reader, self.w.canvas, self.w.canvas.viewport(), self.w):
            target.installEventFilter(self)

    def _viewer_bar(self):
        w = self.w
        w.toolbar, row = _row(w.reader, "bar")
        self.layout.addWidget(w.toolbar)
        item = partial(_item, row)
        item("viewInfo", w.details, "图片信息  I", "info")
        w.position = QLabel()
        w.position.setObjectName("viewerPosition")
        row.addWidget(w.position)
        self.balance = QSpacerItem(0, 0)
        row.addItem(self.balance)
        row.addStretch()
        self.wheel = item("viewWheel", self.wheel_menu, "滚轮模式", "wheel")
        self.fit = item("viewSize", self.toggle_size, "原始大小 / 适合窗口", "fit")
        self.fit.setCheckable(True)
        w.percent = item(
            "viewPercent", lambda: w.canvas.set_mode("actual"), "原始大小  1", text="100%"
        )
        w.percent.setFixedWidth(66)
        w.canvas.zoomed.connect(self.zoomed)
        item("viewZoomIn", lambda: w.canvas.zoom(1.1 if w.config["classic"] else 1.2), "放大  +", "plus")
        item("viewZoomOut", lambda: w.canvas.zoom(1 / (1.1 if w.config["classic"] else 1.2)), "缩小  -", "minus")
        row.addSpacing(6)
        self.prev_button = item("viewPrev", lambda: w.turn(-1), "上一张  ←", "left")
        w.play = item("viewPlay", w.slideshow, "播放幻灯片  F5", "play")
        self.next_button = item("viewNext", lambda: w.turn(1), "下一张  →", "right")
        row.addSpacing(6)
        item("viewRotateL", lambda: w.rotate(-1), "向左旋转  Shift+R", "previousRotation")
        item("viewRotateR", lambda: w.rotate(1), "向右旋转  R", "rotate")
        self.crop = item("viewCrop", lambda: w.edit("crop"), "裁剪  C", "crop")
        item("viewDelete", w.trash, "移至回收站  Delete", "trash")
        item("viewPrint", lambda: w.batch("print"), "批量排版打印  Ctrl+P", "printer")
        self.more = item("viewMore", self.more_menu, "更多操作", "more")
        row.addStretch()
        w.star = item("viewFavorite", w.favorite, "收藏或取消收藏  F", "star")
        w.star.setCheckable(True)
        item("viewManage", self.manage, "图片管理  G", "grid")
        self.full_button = item("viewFull", w.full, "全屏切换  F11", "full")

    def _overlays(self):
        w = self.w
        self.edge_buttons = []
        for symbol, step, tip in (("left", -1, "上一张  ←"), ("right", 1, "下一张  →")):
            arrow = button("", lambda n=step: w.turn(n), symbol, tip)
            arrow.setParent(w.reader)
            arrow.setObjectName("edgePrev" if step == -1 else "edgeNext")
            arrow.setFixedSize(58, 58)
            arrow.setIcon(icon(symbol, "#ffffff", 36))
            arrow.setIconSize(QSize(36, 36))
            arrow.setStyleSheet("""
                QPushButton {padding:0; background:rgba(44,61,76,45);
                  border:3px solid rgba(255,255,255,190); border-radius:29px}
                QPushButton:hover {background:rgba(39,71,94,133)}
                QPushButton:pressed {background:rgba(15,70,121,190)}
            """)
            arrow.hide()
            self.edge_buttons.append(arrow)
        self.edge_timer = QTimer(self, singleShot=True, interval=1800)
        self.edge_timer.timeout.connect(self.hide_edges)
        self.close_show = button("×  关闭", w.full, tip="退出放映  Esc")
        self.close_show.setParent(w.reader)
        self.close_show.setObjectName("slideClose")
        self.close_show.setFixedSize(70, 30)
        self.close_show.setStyleSheet("""
            QPushButton {background:rgba(48,48,48,200);color:white;border-radius:0;
                         border-bottom-left-radius:9px;padding:2px 6px}
            QPushButton:hover {background:#b74545}
        """)
        self.close_show.hide()
        self.feedback = QLabel(w.reader)
        self.feedback.setObjectName("pauseFeedback")
        self.feedback.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.feedback.setAlignment(Qt.AlignCenter)
        self.feedback.setFixedSize(74, 74)
        self.feedback.setStyleSheet("background:rgba(0,0,0,95);border-radius:37px")
        self.feedback.setPixmap(icon("pause", "#ffffff", 42).pixmap(42, 42))
        self.feedback.hide()
        self.feedback_timer = QTimer(self, singleShot=True, interval=900)
        self.feedback_timer.timeout.connect(self.feedback.hide)

    def edges(self, show):
        visible = bool(show and self.classic_overlay and self.w.paths and not self.presenting)
        for arrow in self.edge_buttons:
            arrow.setVisible(visible)
        if visible:
            self.edge_timer.start()
        else:
            self.edge_timer.stop()

    def hide_edges(self):
        self.edges(any(b.underMouse() for b in self.edge_buttons))

    def _slide_bar(self):
        w = self.w
        self.bar, row = _row(w.reader, "slideBar")
        self.bar.setStyleSheet(FLOAT_STYLE)
        self.bar.hide()
        item = partial(_item, row)
        self.page = QLabel()
        self.page.setObjectName("slidePosition")
        self.page.setAlignment(Qt.AlignCenter)
        self.page.setMinimumWidth(64)
        row.addWidget(self.page)
        row.addStretch()
        self.less = item("slideLess", lambda: self.seconds.stepDown(), "缩短播放间隔", "minus")
        self.seconds = QSpinBox()
        self.seconds.setObjectName("slideSeconds")
        self.seconds.setAccessibleName("播放间隔")
        self.seconds.setRange(1, 120)
        self.seconds.setSuffix(" 秒")
        self.seconds.setButtonSymbols(QSpinBox.NoButtons)
        self.seconds.setAlignment(Qt.AlignCenter)
        self.seconds.setFixedWidth(60)
        self.seconds.setKeyboardTracking(False)
        self.seconds.valueChanged.connect(self.interval)
        self.seconds.editingFinished.connect(lambda: w.canvas.setFocus())
        row.addWidget(self.seconds)
        self.more_time = item("slideMore", lambda: self.seconds.stepUp(), "延长播放间隔", "plus")
        row.addStretch()
        item("slidePrev", lambda: self.move(-1), "上一张  ←", "left")
        self.toggle = item("slideToggle", self.toggle_pause, "播放 / 暂停  空格", "pause")
        item("slideNext", lambda: self.move(1), "下一张  →", "right")
        row.addStretch()
        self.effects = QComboBox()
        self.effects.setObjectName("slideEffect")
        self.effects.setAccessibleName("过渡效果")
        self.effects.addItems(EFFECTS)
        self.effects.setFocusPolicy(Qt.NoFocus)
        self.effects.setMinimumWidth(94)
        self.effects.currentIndexChanged.connect(partial(self.option, "effect"))
        row.addWidget(self.effects)
        self.song = item("slideMusic", self.choose_music, "选择背景音乐", "music")
        self.mute = item("slideMute", self.toggle_mute, "静音", "sound")
        self.mute.setCheckable(True)
        self.mute.setChecked(w.settings.value("playback/muted", False, type=bool))
        # Resource 514 declares a separate vertical level control and a mute toggle.
        self.panel = QFrame(w.reader)
        self.panel.setObjectName("slideVolumePanel")
        self.panel.setStyleSheet(FLOAT_STYLE)
        self.panel.setFixedSize(38, 126)
        panel_layout = QVBoxLayout(self.panel)
        panel_layout.setContentsMargins(2, 7, 2, 2)
        panel_layout.setSpacing(3)
        self.panel.hide()
        self.dismiss_volume = QTimer(self, singleShot=True, interval=350)
        self.dismiss_volume.timeout.connect(self.panel.hide)
        self.volume = QSlider(Qt.Vertical)
        self.volume.setAccessibleName("音乐音量")
        self.volume.setObjectName("slideVolume")
        self.volume.setRange(0, 100)
        self.volume.setValue(w.settings.value("playback/volume", 75, type=int))
        self.volume.setFocusPolicy(Qt.NoFocus)
        self.volume.valueChanged.connect(self.set_volume)
        panel_layout.addWidget(self.volume, 1, Qt.AlignHCenter)
        self.panel_mute = _item(panel_layout, "slideMutePopup", self.mute.click, "静音", "sound")
        self.panel_mute.setFocusPolicy(Qt.NoFocus)
        self.panel.installEventFilter(self)
        self.mute.installEventFilter(self)
        row.addStretch()
        self.settings = item("slideSettings", self.settings_menu, "播放设置", text="设置")
        item("slideExit", w.full, "退出放映  Esc", text="退出")

    def paint_icons(self):
        fg = DARK_FG if self.floating else self.foreground
        for child in self.w.toolbar.children():
            if name := child.property("viewerSymbol"):
                if self.classic_overlay:
                    name = CLASSIC_ICONS.get(name, name)
                    if child is self.fit and self.w.canvas.mode != "actual":
                        name = "actual"
                size = 28 if name in ("roundLeft", "roundRight") else 19
                child.setIconSize(QSize(size, size))
                child.setIcon(icon(name, fg, n=max(24, size)))

    def zoomed(self, percent):
        self.w.percent.setText(f"{percent}%" if percent else "<1%")
        actual = self.w.canvas.mode == "actual"
        self.fit.setChecked(actual)
        if self.classic_overlay:
            self.fit.setIcon(icon("fit" if actual else "actual", self.foreground))

    def toggle_size(self):
        c = self.w.canvas
        c.set_mode("fit" if c.mode == "actual" else "actual")

    def manage(self):
        if self.w.isFullScreen():
            self.w.full()
        self.w.manage()

    def option(self, key, value):
        self.w.config[key] = value
        self.w.settings.setValue("options/" + key, value)

    def wheel_menu(self):
        def change(mode):
            self.option("wheel", mode)
            self.w.canvas.wheel = mode
            self.refresh()

        _choose(self.wheel, WHEEL, self.w.config["wheel"], change)

    def more_menu(self):
        w = self.w
        menu = QMenu(self.more)
        if self.classic_overlay:
            self.more_panel(menu)
            extras = menu.addMenu("其他操作")
            extras.addAction("全屏", w.full)
            extras.addAction("原始大小", lambda: w.canvas.set_mode("actual"))
            extras.addSeparator()
        else:
            for key, label, hint in MORE_OPTIONS:
                if not w.config["classic"] and key != "thumbs":
                    continue
                action = menu.addAction(label)
                action.setCheckable(True)
                action.setChecked(w.config[key])
                action.setToolTip(hint)
                action.toggled.connect(partial(self.view_option, key))
            menu.addSeparator()
            menu.addAction("修改尺寸…", lambda: w.edit("resize"))
            menu.addAction("截屏", w.capture)
            menu.addAction("播放幻灯片", w.slideshow)
            menu.addAction("偏好设置…", w.preferences)
            extras = menu
        for text, fn in (
            ("图片编辑…", w.edit),
            ("裁剪…", lambda: w.edit("crop")),
            ("提取文字…", lambda: w.smart(False)),
            ("图片设计…", w.design),
            ("另存为…", w.save),
            ("复制图片", w.copy),
            ("在资源管理器中定位", w.locate),
        ):
            extras.addAction(text).triggered.connect(lambda checked=False, cb=fn: cb())
        _popup(self.more, menu)

    def view_option(self, key, checked):
        self.option(key, checked)
        if key == "thumbs":
            self.sync_strip()
        else:
            self.w.canvas.configure_view(self.w.config)
            self.schedule_mask()

    def more_panel(self, menu):
        w = self.w
        menu.setStyleSheet(MORE_STYLE)
        panel = QWidget()
        panel.setMinimumWidth(270)
        column = QVBoxLayout(panel)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(0)
        for key, title, hint in MORE_OPTIONS:
            toggle = _MoreSwitch(key, title, hint, w.config[key])
            toggle.toggled.connect(partial(self.view_option, key))
            column.addWidget(toggle)
        tools = QFrame()
        tools.setObjectName("quickTools")
        row = QHBoxLayout(tools)
        row.setContentsMargins(8, 6, 8, 5)
        row.setSpacing(1)
        column.addWidget(tools)

        def run(callback):
            menu.close()
            callback()

        for text, glyph, callback in (
            ("修改尺寸", "resizeImage", lambda: w.edit("resize")),
            ("截屏", "scissors", w.capture),
            ("幻灯片", "play", w.slideshow),
            ("设置", "settingsGear", w.preferences),
        ):
            tool = QToolButton()
            tool.setToolButtonStyle(Qt.ToolButtonTextUnderIcon)
            tool.setText(text)
            tool.setAccessibleName(text)
            tool.setIcon(icon(glyph, "#425360"))
            tool.setIconSize(QSize(22, 22))
            tool.setCursor(Qt.PointingHandCursor)
            tool.setMinimumHeight(56)
            tool.clicked.connect(lambda checked=False, cb=callback: run(cb))
            row.addWidget(tool, 1)
        action = QWidgetAction(menu)
        action.setDefaultWidget(panel)
        menu.addAction(action)

    def refresh(self):
        w = self.w
        self.sync_strip()
        if not w.paths:
            self.edges(False)
        self.wheel.setToolTip(f"{WHEEL[w.config['wheel']]}，点此切换")
        if self.presenting:
            page = w.position.text()
            if w.config["classic"]:
                page = f"第{w.idx + 1}/{len(w.paths)}张"
            self.page.setText(page)
            with QSignalBlocker(self.seconds), QSignalBlocker(self.effects):
                self.seconds.setValue(w.config["interval"])
                self.effects.setCurrentIndex(w.config["effect"])
            self.toggle.setIcon(icon("pause" if w.slide.isActive() else "play", DARK_FG))
            self.toggle.setToolTip("暂停  空格" if w.slide.isActive() else "继续  空格")

    def schedule_mask(self):
        if self.floating and self.w.config["transparent_full"]:
            self.mask_timer.start()

    def update_mask(self):
        from PySide6.QtCore import QRect
        from PySide6.QtGui import QRegion

        w = self.w
        if not (self.floating and not self.presenting and w.config["transparent_full"]
                and w.stacked.currentWidget() is w.reader and w.image is not None):
            if not w.mask().isEmpty():
                w.clearMask()
            return
        canvas = w.canvas
        viewport = canvas.viewport()
        box = canvas.mapFromScene(canvas.item.sceneBoundingRect()).boundingRect()
        box = box.intersected(viewport.rect()).translated(viewport.mapTo(w, QPoint()))
        region = QRegion(box)
        for bar in (w.toolbar, w.framebar, getattr(canvas, "overview_panel", None)):
            if bar is not None and bar.isVisible():
                region |= QRegion(QRect(bar.mapTo(w, QPoint()), bar.size()))
        if region != w.mask():
            w.setMask(region)

    def page_changed(self, _index):
        self.edges(False)
        if self.w.stacked.currentWidget() is self.w.reader:
            self.reveal()
        else:
            self.idle.stop()
        self.update_mask()

    def apply_layout(self):
        """Only the non-classic window allocates canvas space to the lower controls."""
        w = self.w
        self.classic_overlay = w.config["classic"] and not self.floating
        if not self.classic_overlay:
            self.edges(False)
        docked = not (self.floating or self.classic_overlay)
        for control in (w.strip, w.toolbar):
            if docked and self.layout.indexOf(control) < 0:
                self.layout.addWidget(control)
            elif not docked and self.layout.indexOf(control) >= 0:
                self.layout.removeWidget(control)
        style = ""
        if self.classic_overlay:
            style = CLASSIC_STYLE
            if not w.tint:
                style += "QFrame#bar {background:#fefefe;}"
        elif self.floating:
            style = FLOAT_STYLE
        w.toolbar.setStyleSheet(style)
        w.toolbar.setFixedHeight(38 if self.classic_overlay else 40)
        # Counter the two additional icons to the right of the paging controls.
        self.balance.changeSize(70 if self.classic_overlay else 0, 0)
        self.prev_button.setFixedWidth(40 if self.classic_overlay else 32)
        self.next_button.setFixedWidth(40 if self.classic_overlay else 32)
        w.toolbar.layout().invalidate()
        w.play.setVisible(not self.classic_overlay)
        self.full_button.setVisible(not self.classic_overlay)
        classic = w.config["classic"]
        self.bar.setStyleSheet(FLOAT_STYLE + (CLASSIC_SLIDES if classic else ""))
        self.seconds.setPrefix("间隔" if classic else "")
        self.seconds.setSuffix("秒" if classic else " 秒")
        self.seconds.setFixedWidth(80 if classic else 60)
        if docked:
            self.idle.stop()
            w.toolbar.show()
        elif w.stacked.currentWidget() is w.reader:
            self.reveal()
        self.sync_strip()
        self.place()

    def sync_strip(self):
        w = self.w
        enabled = w.config["thumbs"]
        just_enabled = enabled and not self.thumbs_enabled
        self.thumbs_enabled = enabled
        if self.classic_overlay and just_enabled and w.stacked.currentWidget() is w.reader:
            w.toolbar.show()
            self.idle.start()
        show = enabled and len(w.paths) > 1 and not self.floating
        show = show and not (self.classic_overlay and w.toolbar.isHidden())
        if show and w.strip.isHidden():
            w.strip.show()
            w.thumbtime.start(5)
        elif not show:
            w.strip.hide()

    def place(self):
        self.schedule_mask()
        w = self.w
        width = w.reader.width()
        docked = not (self.floating or self.classic_overlay)
        self.crop.setVisible(width >= 820 and docked)
        w.percent.setVisible(width >= 760 and docked)
        w.position.setVisible(width >= 680 and not self.classic_overlay)
        if self.classic_overlay:
            left, right = self.edge_buttons
            y = (w.reader.height() - left.height()) // 2
            left.move(16, y)
            right.move(width - right.width() - 16, y)
            y = w.reader.height() - w.toolbar.height()
            if w.framebar.isVisible():
                y -= w.framebar.height()
            w.toolbar.setGeometry(0, max(0, y), width, w.toolbar.height())
            w.strip.setGeometry(0, max(0, y - w.strip.height()), width, w.strip.height())
            w.strip.raise_()
            w.toolbar.raise_()
            return
        if not self.floating:
            return
        active = self.bar if self.presenting else self.w.toolbar
        # 872 × 50 at 125% and 1047 × 60 at 150% both map to ~698 × 40.
        span = min(width, 698)
        if self.presenting:
            self.close_show.move(width - self.close_show.width(), 0)
            self.feedback.move(w.reader.rect().center() - self.feedback.rect().center())
            self.page.setVisible(span >= 570)
            self.less.setVisible(span >= 525)
            self.more_time.setVisible(span >= 525)
        margin = 40 if self.presenting and w.config["classic"] else 12
        y = w.reader.height() - active.height() - margin
        if self.w.framebar.isVisible() and not self.presenting:
            y -= self.w.framebar.height()
        active.setGeometry((width - span) // 2, max(0, y), span, active.height())
        active.raise_()
        if self.panel.isVisible():
            self.show_volume()

    def show_volume(self):
        if not self.presenting or not self.bar.isVisible():
            return
        x = self.mute.mapTo(self.w.reader, self.mute.rect().center()).x()
        self.panel.move(x - self.panel.width() // 2, self.bar.y() - self.panel.height() - 3)
        self.panel.show()
        self.panel.raise_()

    def fullscreen(self, enabled):
        if enabled != self.floating:
            self.floating = enabled
            if not enabled:
                self.bar.hide()
            self.apply_layout()
            self.paint_icons()
            if not enabled:
                self.edges(True)
        self.reveal()
        self.update_mask()

    def reveal(self):
        if not (self.floating or self.classic_overlay):
            return
        self.w.toolbar.setVisible(not self.presenting)
        self.bar.setVisible(self.presenting)
        self.close_show.setVisible(self.presenting)
        self.sync_strip()
        self.place()
        self.idle.start()

    def conceal(self):
        if not (self.floating or self.classic_overlay):
            return
        active = self.bar if self.presenting else self.w.toolbar
        if (
            active.underMouse()
            or (self.presenting and self.close_show.underMouse())
            or (self.w.strip.isVisible() and self.w.strip.underMouse())
            or self.panel.isVisible()
            or QApplication.activePopupWidget()
            or self.seconds.hasFocus()
            or not self.w.slide.isActive()
            and self.presenting
        ):
            self.idle.start()
            return
        active.hide()
        self.close_show.hide()
        self.w.strip.hide()
        self.update_mask()

    def eventFilter(self, watched, event):
        kind = event.type()
        if kind == QEvent.Resize and watched is self.w.reader:
            self.place()
        if kind == QEvent.MouseMove and watched is self.w.canvas.viewport():
            if self.classic_overlay:
                pt = event.position()
                margin = min(160, max(84, watched.width() // 8))
                self.edges(not event.buttons() and min(pt.x(), watched.width() - pt.x()) < margin)
            if self.floating or (self.classic_overlay and not event.buttons() and
                                 event.position().y() >= watched.height() - self.w.toolbar.height() - 8):
                self.reveal()
        if not self.floating:
            return False
        if watched in (self.panel, self.mute):
            if kind == QEvent.Enter:
                self.dismiss_volume.stop()
                self.show_volume()
            elif kind == QEvent.Leave:
                self.dismiss_volume.start()
        if (
            self.presenting
            and kind in (QEvent.ShortcutOverride, QEvent.KeyPress)
            and not self.seconds.hasFocus()
            and not event.modifiers()
            and event.key() in (Qt.Key_Space, Qt.Key_Left, Qt.Key_Right)
            and not QApplication.activePopupWidget()
        ):
            event.accept()
            if kind == QEvent.KeyPress:
                if event.key() == Qt.Key_Space:
                    if not event.isAutoRepeat():
                        self.toggle_pause()
                else:
                    self.move(1 if event.key() == Qt.Key_Right else -1)
            return True
        return False

    def begin(self):
        self.presenting = True
        self.edges(False)
        self.update_mask()
        self.refresh()
        self.reveal()
        self.sound_changed(reload=True)

    def finish(self):
        if self.presenting:
            self.presenting = False
            self.w.slide.stop()
            if self.has_music:
                dialogs.music(device=self.device)
            self.has_music = False
            self.feedback_timer.stop()
            self.feedback.hide()
            self.close_show.hide()
            self.panel.hide()
            self.bar.hide()
            self.reveal()

    def interval(self, seconds):
        self.option("interval", seconds)
        self.w.slide.setInterval(seconds * 1000)
        self.reveal()

    def toggle_pause(self):
        if self.w.slide.isActive():
            self.w.slide.stop()
            self.feedback.show()
            self.feedback.raise_()
            self.feedback_timer.start()
            self.sound_command("pause")
        else:
            self.w.slide.start(self.w.config["interval"] * 1000)
            self.feedback_timer.stop()
            self.feedback.hide()
            self.sound_command("resume")
        self.refresh()
        self.reveal()

    def move(self, delta):
        w = self.w
        if not w.paths:
            return
        index = w.idx + delta
        if not w.config["loop"] and not 0 <= index < len(w.paths):
            return
        for overlay in w.canvas.findChildren(QWidget, "slideOverlay"):
            overlay.hide()
            overlay.deleteLater()
        if w.display(index % len(w.paths)):
            w.queue, w.played = [], 1
            if w.slide.isActive():
                w.slide.start()
            self.reveal()

    def settings_menu(self):
        w = self.w
        menu = QMenu(self.settings)

        def change(index):
            self.option("order", index)
            w.queue, w.played = [], 1

        for i, name in enumerate(ORDER):
            a = menu.addAction(name)
            a.setCheckable(True)
            a.setChecked(w.config["order"] == i)
            a.triggered.connect(lambda checked=False, n=i: change(n))
        menu.addSeparator()
        loop = menu.addAction("循环播放")
        loop.setCheckable(True)
        loop.setChecked(w.config["loop"])
        loop.toggled.connect(partial(self.option, "loop"))
        clear = menu.addAction("移除背景音乐")
        clear.setEnabled(bool(w.config["music"]))
        clear.triggered.connect(lambda: self.change_music(""))
        _popup(self.settings, menu)

    def choose_music(self):
        path, _ = QFileDialog.getOpenFileName(
            self.w, "选择背景音乐", self.w.config["music"], "音乐 (*.mp3 *.wav *.wma)"
        )
        if path:
            self.change_music(path)

    def change_music(self, path):
        self.option("music", path)
        self.sound_changed(reload=True)

    def set_volume(self, value):
        self.w.settings.setValue("playback/volume", value)
        if self.mute.isChecked() and value:
            self.mute.setChecked(False)
            self.w.settings.setValue("playback/muted", False)
        self.sound_changed()

    def toggle_mute(self):
        if self.volume.value() == 0:
            self.mute.setChecked(False)
        self.w.settings.setValue("playback/muted", self.mute.isChecked())
        if not self.mute.isChecked() and not self.volume.value():
            self.volume.setValue(75)
        else:
            self.sound_changed()

    def sound_changed(self, reload=False):
        level = 0 if self.mute.isChecked() else self.volume.value()
        for b in (self.mute, self.panel_mute):
            b.setIcon(icon("sound" if level else "mute", DARK_FG))
        self.mute.setToolTip("")
        self.mute.setAccessibleName("静音，悬停调节音量" if level else "恢复声音，悬停调节音量")
        self.panel_mute.setToolTip("静音" if level else "恢复声音")
        self.volume.setToolTip(f"音量 {level}%")
        if reload:
            path = self.w.config["music"]
            self.song.setToolTip(Path(path).name if path else "选择背景音乐")
            self.sound_command("open", level)
        else:
            self.sound_command("volume", level)

    def sound_command(self, command, level=0):
        if not self.has_music and command != "open":
            return
        path = self.w.config["music"]
        try:
            if command == "open":
                if path or self.has_music:
                    dialogs.music(path, volume=level, device=self.device)
                self.has_music = bool(path)
                if self.has_music and not self.w.slide.isActive():
                    dialogs.music(command="pause", device=self.device)
            else:
                dialogs.music(command=command, volume=level, device=self.device)
        except (ValueError, OSError) as exc:
            self.has_music = False
            dialogs.music(device=self.device)
            QMessageBox.warning(self.w, "背景音乐", str(exc))

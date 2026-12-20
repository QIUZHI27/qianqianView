"""Shared desktop controls for 千千看图."""
from functools import lru_cache
from pathlib import Path
from localdata import PRODUCT

from PySide6.QtCore import Qt, Signal, QRect, QRectF, QPoint, QPointF, QSize, QEvent
from PySide6.QtGui import (
    QIcon,
    QPainter,
    QPen,
    QPixmap,
    QPalette,
    QColor,
    QLinearGradient,
    QPainterPath,
    QFont,
)
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import (
    QWidget,
    QPushButton,
    QLabel,
    QVBoxLayout,
    QHBoxLayout,
    QGraphicsScene,
    QGraphicsView,
    QFrame,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QScrollArea,
    QTabWidget,
    QListWidget,
    QComboBox,
    QSpinBox,
    QCheckBox,
    QRadioButton,
    QLineEdit,
    QFileDialog,
)
from images import pillow

PATHS = {
    "open": "M2 17V5h7l3 3h10v3M2 19l3-8h18l-3 8H2Z",
    "files": "M4 3h12l4 4v14H4ZM15 3v6h5M8 13h8m-8 4h6",
    "grid": "M3 3h7v7H3ZM14 3h7v7h-7ZM3 14h7v7H3ZM14 14h7v7h-7Z",
    "capture": "M9 3H3v6M15 3h6v6M3 15v6h6M21 15v6h-6M7 7h10v10H7Z",
    "cutout": "M3 9V3h6m6 0h6v6M3 15v6h6m6 0h6v-6M8 18v-2a4 4 0 0 1 8 0v2M9 9a3 3 0 1 0 6 0a3 3 0 1 0-6 0",
    "edit": "M4 20l5-1L21 7l-4-4L5 15ZM14 6l4 4M13 21h8",
    "tools": "M4 8l8-5 8 5-8 5ZM4 12l8 5 8-5M4 16l8 5 8-5",
    "left": "M15 5l-7 7 7 7",
    "right": "M9 5l7 7-7 7",
    "save": "M4 4h13l3 3v13H4ZM8 4v6h8V4M8 20v-6h8v6",
    "fit": "M3 9V4h5M16 4h5v5M3 15v5h5M16 20h5v-5M7 9h10v6H7Z",
    "full": "M3 9V3h6M15 3h6v6M3 15v6h6M21 15v6h-6",
    "play": "M7 4l12 8-12 8Z",
    "pause": "M8 5v14M16 5v14",
    "rotate": "M19 3v6h-6M19 9a8 8 0 1 0 0 7",
    "star": "M12 3l3 6 6 1-4.5 4.5 1 6.5-5.5-3-5.5 3 1-6.5L3 10l6-1Z",
    "info": "M12 3a9 9 0 1 0 .01 0M12 11v6M12 7v.5",
    "minus": "M5 12h14",
    "plus": "M5 12h14M12 5v14",
    "scan": "M3 8V4h4M17 4h4v4M3 16v4h4M17 20h4v-4M8 9h8M12 9v7",
    "crop": "M6 3v15h15M3 6h15v15",
    "trash": "M3 6h18M9 6V3h6v3M6 6l1 15h10l1-15M10 10v7M14 10v7",
}


@lru_cache(maxsize=1)
def _application_icon():
    source = QPixmap(str(Path(__file__).with_name(PRODUCT + ".png")))
    if source.isNull():
        raise RuntimeError("千千看图图标缺失或无法读取，请检查安装文件。")
    artwork = QIcon()
    for size in (16, 20, 24, 29, 32, 40, 48, 58, 64, 80, 96, 128, 160, 256):
        artwork.addPixmap(source.scaled(size, size, Qt.KeepAspectRatio, Qt.SmoothTransformation))
    return artwork


def icon(name, color="#c3d2dc", n=24):
    if name == "app":
        return QIcon(_application_icon())
    content = (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24"><path d="{PATHS[name]}" '
        f'stroke="{color}" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" fill="none"/></svg>'
    )
    pm = QPixmap(n * 2, n * 2)
    pm.fill(Qt.transparent)
    painter = QPainter(pm)
    QSvgRenderer(content.encode()).render(painter)
    painter.end()
    pm.setDevicePixelRatio(2)
    return QIcon(pm)


def button(text, callback, symbol=None, tip="", primary=False):
    b = QPushButton(text)
    b.setProperty("glyph", symbol or "")
    if symbol:
        b.setIcon(icon(symbol, "#0e302c" if primary else "#c3d2dc"))
        b.setIconSize(QSize(19, 19))
    if primary:
        b.setObjectName("primary")
    b.setToolTip(tip or text)
    b.setAccessibleName(text or tip)
    b.clicked.connect(lambda checked=False: callback())
    b.setCursor(Qt.PointingHandCursor)
    b.setFocusPolicy(Qt.NoFocus)
    if not text:
        b.setFixedSize(34, 34)
    return b


def style(app):
    app.setStyle("Fusion")
    p = app.palette()
    for role, col in [
        (QPalette.Window, "#15191f"),
        (QPalette.WindowText, "#e0e8ef"),
        (QPalette.Text, "#e0e8ef"),
        (QPalette.Base, "#11161b"),
        (QPalette.AlternateBase, "#1b232b"),
        (QPalette.Button, "#25303a"),
        (QPalette.ButtonText, "#e0e8ef"),
        (QPalette.Highlight, "#328677"),
        (QPalette.HighlightedText, "#ffffff"),
        (QPalette.PlaceholderText, "#80919f"),
        (QPalette.ToolTipBase, "#29343b"),
        (QPalette.ToolTipText, "#ffffff"),
    ]:
        p.setColor(role, QColor(col))
    p.setColor(QPalette.Disabled, QPalette.ButtonText, QColor("#637080"))
    app.setPalette(p)
    app.setFont(QFont("Microsoft YaHei UI", 10))
    app.setStyleSheet("""
      QMenuBar {background:#171d24;padding:3px} QMenuBar::item {padding:5px 11px;}
      QMenuBar::item:selected, QMenu::item:selected {background:#28413f;}
      QMenu {background:#202831; border:1px solid #384550;padding:6px;}
      QMenu::item {padding:7px 24px;} QMenu::separator {height:1px;background:#39434e;margin:5px;}
      QToolTip {color:#ecfaf6;background:#29343b;border:1px solid #414d55;padding:4px;}
      QPushButton {border:1px solid transparent;background:#28323c;padding:6px 10px;border-radius:6px;}
      QPushButton:hover {background:#36434f;} QPushButton:pressed,QPushButton:checked {background:#285149;color:#9debd9;}
      QPushButton#primary {color:#10332e;background:#68d8bc;font-weight:bold;padding:8px 18px;}
      QPushButton#primary:hover {background:#90e8cf;}
      QPushButton:disabled {color:#647383;background:#20262d;}
      QFrame#bar {background:#1b222b;border-top:1px solid #2b333c;}
      QFrame#bar QPushButton {background:transparent;padding:5px 8px;}
      QFrame#bar QPushButton:hover {background:#303e48;} QFrame#bar QPushButton:checked {background:#23443e;}
      QLineEdit,QComboBox,QSpinBox,QDoubleSpinBox {border:1px solid #35424d;background:#10151b;padding:5px;border-radius:4px;}
      QLineEdit:focus {border-color:#61d1b2;}
      QGroupBox {border:1px solid #35404a; border-radius:6px; margin-top:12px; padding-top:10px;}
      QGroupBox::title {subcontrol-origin:margin;left:10px;padding:0 5px;}
      QTabBar::tab {padding:7px 12px;background:#222b35;} QTabBar::tab:selected {border-bottom:2px solid #61d1b2;}
      QStatusBar {background:#171d24;color:#99aab8;} QStatusBar::item {border:none;}
      QListWidget#gallery {background:#11161c;border:none;outline:0;}
      QListWidget#gallery::item {border:1px solid transparent;border-radius:6px;padding:3px;}
      QListWidget#gallery::item:selected {background:#203c3b;border:1px solid #64c5af;}
      QListWidget#gallery::item:hover {background:#233039;}
      QScrollBar:vertical {width:12px;} QScrollBar:horizontal {height:12px;}
      QLabel#muted {color:#92a4b4;} QLabel#headline {font-size:24px;font-weight:bold;}
    """)


class Home(QWidget):
    def __init__(self, window):
        super().__init__()
        col = QVBoxLayout(self)
        col.setSpacing(14)
        col.addStretch(4)
        brand = QLabel()
        brand.setPixmap(icon("app", n=80).pixmap(QSize(80, 80)))
        col.addWidget(brand, 0, Qt.AlignHCenter)
        for value, name in [
            (PRODUCT, "headline"),
            ("将图片、文件夹或 PDF 拖到这里", "muted"),
        ]:
            lab = QLabel(value)
            lab.setObjectName(name)
            col.addWidget(lab, 0, Qt.AlignHCenter)
        col.addSpacing(8)
        row = QHBoxLayout()
        row.addStretch()
        self.open_button = button("打开图片", window.pick, "files", "打开图片或文档  Ctrl+O", True)
        row.addWidget(self.open_button)
        row.addWidget(button("打开文件夹", window.folder, "open", "Ctrl+Shift+O"))
        row.addStretch()
        col.addLayout(row)
        shortcuts = QHBoxLayout()
        shortcuts.addStretch()
        self.actions_by_tool = {}
        for tool, label, glyph in [
            ("design", "图片设计", "tools"), ("ocr", "文字识别", "scan"),
            ("cutout", "智能抠图", "cutout"), ("edit", "图片编辑", "edit"),
        ]:
            control = button(label, lambda key=tool: window.start_tool(key), glyph)
            self.actions_by_tool[tool] = control
            shortcuts.addWidget(control)
        shortcuts.addStretch()
        col.addLayout(shortcuts)
        col.addSpacing(18)
        self.recent = QHBoxLayout()
        col.addLayout(self.recent)
        col.addStretch(5)

    def paintEvent(self, event):
        painter = QPainter(self)
        if getattr(self, "light", False):
            painter.fillRect(self.rect(), QColor("#f8fdff"))
            painter.end()
            return
        grad = QLinearGradient(0, 0, self.width(), self.height())
        grad.setColorAt(0, QColor("#18282d"))
        grad.setColorAt(0.6, QColor("#12171e"))
        grad.setColorAt(1, QColor("#19202a"))
        painter.fillRect(self.rect(), grad)
        painter.setRenderHint(QPainter.Antialiasing)
        for i, c in enumerate(("#1e343b", "#20333b", "#1b2a33")):
            path = QPainterPath()
            w, h = self.width(), self.height()
            path.moveTo(0, h * (0.69 + 0.07 * i))
            path.cubicTo(
                w * 0.28,
                h * (0.96 + 0.11 * i),
                w * 0.79,
                h * (0.58 + 0.11 * i),
                w,
                h * (0.84 - 0.06 * i),
            )
            path.lineTo(w, h)
            path.lineTo(0, h)
            painter.fillPath(path, QColor(c))
        painter.end()


class Overview(QWidget):
    """A viewport overlay in scene coordinates, including view-only rotation."""

    def __init__(self, canvas):
        super().__init__(canvas.viewport())
        self.canvas = canvas
        self.setObjectName("imageOverview")
        self.setAccessibleName("鸟瞰图")
        self.setToolTip("单击定位，拖动蓝框移动查看区域")
        self.setCursor(Qt.OpenHandCursor)
        self.offset = None
        self.preview = QRectF()
        self._cache_key = None
        self.hide()

    def sync(self):
        canvas = self.canvas
        view = canvas.viewport()
        rect = canvas.item.sceneBoundingRect()
        factor = canvas.transform().m11()
        if (not canvas.overview or rect.isEmpty() or view.width() < 120 or view.height() < 120
                or (rect.width() * factor <= view.width() + .5 and
                    rect.height() * factor <= view.height() + .5)):
            self.hide()
            self.offset = None
            self.setCursor(Qt.OpenHandCursor)
            return
        scale = min(min(164, view.width() * .25) / rect.width(),
                    min(132, view.height() * .25) / rect.height())
        size = rect.size() * scale
        width = max(34, round(size.width()) + 10)
        height = max(34, round(size.height()) + 10)
        self.preview = QRectF((width - size.width()) / 2, (height - size.height()) / 2,
                              size.width(), size.height())
        # Leave room below the navigator for the floating toolbar and filmstrip.
        bottom = min(148, view.height() // 3)
        self.setGeometry(view.width() - width - 16, view.height() - bottom - height, width, height)
        self.show()
        self.update()

    def visible_box(self):
        scene = self.canvas.item.sceneBoundingRect()
        if scene.isEmpty():
            return QRectF()
        visible = self.canvas.mapToScene(self.canvas.viewport().rect()).boundingRect().intersected(scene)
        scale = self.preview.width() / scene.width()
        return QRectF(self.preview.topLeft() + (visible.topLeft() - scene.topLeft()) * scale,
                      visible.size() * scale)

    def paintEvent(self, event):
        scene = self.canvas.item.sceneBoundingRect()
        if scene.isEmpty():
            return
        # Scrolling changes the blue box, not the thumbnail. Cache the small
        # rendering so dragging does not resample the entire source each time.
        ratio = self.devicePixelRatioF()
        key = (self.canvas.item.pixmap().cacheKey(), self.canvas.item.rotation(), self.size(), ratio)
        if key != self._cache_key:
            self._thumbnail = QPixmap(self.size() * ratio)
            self._thumbnail.setDevicePixelRatio(ratio)
            self._thumbnail.fill(Qt.transparent)
            image = QPainter(self._thumbnail)
            image.setRenderHint(QPainter.SmoothPixmapTransform)
            self.canvas.scene().render(image, self.preview, scene, Qt.IgnoreAspectRatio)
            image.end()
            self._cache_key = key
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(30, 40, 55, 205))
        p.drawPixmap(0, 0, self._thumbnail)
        box = self.visible_box()
        shade = QPainterPath()
        shade.addRect(self.preview)
        shade.addRect(box)
        p.fillPath(shade, QColor(0, 0, 0, 100))
        p.setPen(QPen(QColor("#188cff"), 2))
        p.drawRect(box)
        p.end()

    def _navigate(self, point):
        scene = self.canvas.item.sceneBoundingRect()
        if scene.isEmpty() or not self.preview.width():
            return
        scale = scene.width() / self.preview.width()
        self.canvas.centerOn(scene.topLeft() + (point - self.offset - self.preview.topLeft()) * scale)

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            visible = self.visible_box()
            pos = event.position()
            self.offset = pos - visible.center() if visible.contains(pos) else QPointF()
            self.setCursor(Qt.ClosedHandCursor)
            self._navigate(pos)
            event.accept()
        else:
            event.ignore()

    def mouseMoveEvent(self, event):
        if self.offset is not None:
            self._navigate(event.position())

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton and self.offset is not None:
            self._navigate(event.position())
            self.offset = None
            self.setCursor(Qt.OpenHandCursor)


class Canvas(QGraphicsView):
    turn = Signal(int)
    double = Signal()
    zoomed = Signal(int)

    def __init__(self):
        super().__init__()
        self.setScene(QGraphicsScene(self))
        self.item = self.scene().addPixmap(QPixmap())
        self.setFrameShape(QFrame.NoFrame)
        self.setBackgroundBrush(QColor("#0e1116"))
        self.setDragMode(QGraphicsView.ScrollHandDrag)
        self.setTransformationAnchor(QGraphicsView.AnchorUnderMouse)
        self.setResizeAnchor(QGraphicsView.AnchorViewCenter)
        self.setRenderHint(QPainter.SmoothPixmapTransform)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.mode = "fit"
        self.wheel = 0
        self.accum = 0
        self.pointer = False
        self._wheel_owner = None
        self._wheel_prompted = False
        self._zoom_tip = None
        self._classic = False
        self._physical_zoom = None
        self.lock_zoom = False
        self.overview = False
        self.overview_panel = Overview(self)

    def configure_view(self, config):
        classic = config.get("classic", False)
        changed = classic != self._classic
        self._classic = classic
        self.overview = classic and config.get("overview", True)
        self.lock_zoom = classic and config.get("lock_zoom", False)
        if changed:
            self._update_scale()
        self.overview_panel.sync()

    def _device_scale(self):
        return self.viewport().devicePixelRatioF() if self._classic else 1.0

    def zoom_percent(self):
        return round((self._physical_zoom or 1.) * 100)

    def _update_scale(self):
        if self.item.pixmap().isNull():
            return
        if self.mode == "manual":
            self.set_zoom(self._physical_zoom)
        else:
            self.set_mode(self.mode)

    def event(self, event):
        handled = super().event(event)
        if event.type() == QEvent.DevicePixelRatioChange and getattr(self, "_classic", False):
            self._update_scale()
        return handled

    def enable_wheel_guide(self, owner):
        """Opt the main viewer into the first-wheel chooser and classic controls."""
        self._wheel_owner = owner

    def _choose_wheel(self):
        from PySide6.QtWidgets import QButtonGroup, QRadioButton

        owner = self._wheel_owner
        self._wheel_prompted = True
        dlg = QDialog(owner)
        dlg.setObjectName("wheelGuide")
        dlg.setWindowTitle("鼠标滚轮设置提示")
        dlg.setMinimumWidth(350)
        dlg.setStyleSheet("""
            QDialog#wheelGuide {background:#fafbfd}
            QLabel, QCheckBox, QRadioButton {color:#22374a}
            QLabel#guideNote {color:#1065b6}
            QRadioButton::indicator {width:13px;height:13px;border-radius:7px;
                border:1px solid #9eaebd;background:white}
            QRadioButton::indicator:checked {border:1px solid #348ce0;
                background:qradialgradient(cx:.5,cy:.5,radius:.5,fx:.5,fy:.5,
                    stop:0 #1583eb,stop:.57 #1583eb,stop:.62 white,stop:1 white)}
            QPushButton {background:#0b7edf;color:white;padding:6px 32px;border-radius:3px}
            QPushButton:hover {background:#086bbe}
        """)
        layout = QVBoxLayout(dlg)
        layout.setContentsMargins(24, 20, 24, 18)
        layout.setSpacing(12)
        layout.addWidget(QLabel("您希望如何使用鼠标滚轮？"))
        choices = QButtonGroup(dlg)
        first = QHBoxLayout()
        layout.addLayout(first)
        for mode, text in enumerate(("缩放图片", "前后翻页", "上下移动图片（长图滚动到边缘后翻页）")):
            radio = QRadioButton(text)
            choices.addButton(radio, mode)
            radio.setChecked(mode == self.wheel)
            (first if mode < 2 else layout).addWidget(radio)
        note = QLabel()
        note.setObjectName("guideNote")
        layout.addWidget(note)

        def update_hint(mode):
            note.setText("按住 Ctrl 滚动鼠标滚轮，可以临时" + ("翻页。" if mode == 0 else "缩放图片。"))

        update_hint(self.wheel)
        choices.idClicked.connect(update_hint)
        bottom = QHBoxLayout()
        remember = QCheckBox("不再提示")
        palette = remember.palette()
        palette.setColor(QPalette.Base, QColor("white"))
        palette.setColor(QPalette.Text, QColor("#0879db"))
        palette.setColor(QPalette.Window, QColor("#fafbfd"))
        remember.setPalette(palette)
        remember.setChecked(True)
        bottom.addWidget(remember)
        bottom.addStretch()
        confirm = QPushButton("确定")
        confirm.setDefault(True)
        confirm.clicked.connect(dlg.accept)
        bottom.addWidget(confirm)
        layout.addSpacing(4)
        layout.addLayout(bottom)
        try:
            if dlg.exec() != QDialog.Accepted:
                return False
            self.wheel = choices.checkedId()
            self.accum = 0
            owner.settings.setValue("viewer/skipWheelGuide", remember.isChecked())
            owner.playback.option("wheel", self.wheel)
            owner.playback.refresh()
            return True
        finally:
            dlg.deleteLater()

    def _show_zoom_tip(self):
        from PySide6.QtCore import QTimer

        if self._zoom_tip is None:
            self._zoom_tip = QLabel(self.viewport())
            self._zoom_tip.setObjectName("wheelZoomTip")
            self._zoom_tip.setAlignment(Qt.AlignCenter)
            self._zoom_tip.setAttribute(Qt.WA_TransparentForMouseEvents)
            self._zoom_tip.setStyleSheet("background:rgba(40,49,60,150);color:white;"
                                         "border-radius:12px;padding:4px 16px;font-size:15px")
            self._zoom_hide = QTimer(self, singleShot=True, interval=850)
            self._zoom_hide.timeout.connect(self._zoom_tip.hide)
        tip = self._zoom_tip
        percent = self.zoom_percent()
        tip.setText(f"{percent}%" if percent else "<1%")
        tip.adjustSize()
        tip.move(self.viewport().rect().center() - tip.rect().center())
        tip.show()
        tip.raise_()
        self._zoom_hide.start()

    def show_image(self, image, reset=True):
        pm = QPixmap.fromImage(image)
        # Scene coordinates remain source pixels. Only the view converts to logical units.
        pm.setDevicePixelRatio(1.)
        self.item.setPixmap(pm)
        if reset:
            if self._zoom_tip is not None:
                self._zoom_tip.hide()
            self.accum = 0
            self.item.setRotation(0)
        self.setSceneRect(self.item.sceneBoundingRect())
        if reset and self.lock_zoom and self._physical_zoom is not None:
            self.mode = "manual"
            self.set_zoom(self._physical_zoom)
            self.centerOn(self.sceneRect().center())
        elif reset:
            self.set_mode("fit")
        elif self.mode != "manual":
            self.set_mode(self.mode)
        self.overview_panel.sync()

    def turn_view(self, direction):
        self.item.setRotation((self.item.rotation() + direction * 90) % 360)
        self.setSceneRect(self.item.sceneBoundingRect())
        if self.mode != "manual":
            self.set_mode(self.mode)
        else:
            self.centerOn(self.sceneRect().center())
        self.overview_panel.sync()

    def set_mode(self, mode):
        rect = self.item.sceneBoundingRect()
        if rect.isEmpty():
            return
        if self._zoom_tip is not None:
            self._zoom_tip.hide()
        self.mode = mode
        ratio = self._device_scale()
        if mode == "fit":
            width, height = self.viewport().width(), self.viewport().height()
            # Only inset downscaled pictures. Preserve full-screen and native-size pixels.
            scaled = rect.width() > width * ratio or rect.height() > height * ratio
            inset = 5 if self._classic and scaled and not self.window().isFullScreen() else 0
            f = min(
                max(1, width - 2 * inset) * ratio / rect.width(),
                max(1, height - 2 * inset) * ratio / rect.height(),
                1,
            )
        elif mode == "width":
            f = self.viewport().width() * ratio / rect.width()
        else:
            f = 1
        self.set_zoom(f)
        self.centerOn(rect.center() if mode != "width" else rect.topLeft())

    def set_zoom(self, f):
        self._physical_zoom = max(0.0001, min(64, f))
        factor = self._physical_zoom / self._device_scale()
        self.resetTransform()
        self.scale(factor, factor)
        self.overview_panel.sync()
        self.zoomed.emit(self.zoom_percent())

    def zoom(self, factor):
        self.mode = "manual"
        self.set_zoom((self._physical_zoom or 1.) * factor)

    def scrollContentsBy(self, dx, dy):
        super().scrollContentsBy(dx, dy)
        if hasattr(self, "overview_panel") and self.overview:
            self.overview_panel.sync()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self.mode != "manual":
            self.set_mode(self.mode)
        elif self._zoom_tip is not None and self._zoom_tip.isVisible():
            self._zoom_tip.move(self.viewport().rect().center() - self._zoom_tip.rect().center())
        self.overview_panel.sync()

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.double.emit()
        else:
            super().mouseDoubleClickEvent(event)

    def mousePressEvent(self, event):
        if self.pointer and event.button() == Qt.LeftButton:
            x = event.position().x()
            if x < 48 or x > self.width() - 48:
                self.turn.emit(-1 if x < 48 else 1)
                return
        super().mousePressEvent(event)

    def wheelEvent(self, event):
        dy = event.angleDelta().y()
        if not dy or self.item.pixmap().isNull():
            event.ignore()
            return
        owner = self._wheel_owner
        classic = owner is not None and owner.config["classic"]
        ctrl = bool(event.modifiers() & Qt.ControlModifier)
        event.accept()
        if classic:
            if self.wheel == 3:
                return
            if not ctrl and not self._wheel_prompted:
                self._wheel_prompted = owner.settings.value("viewer/skipWheelGuide", False, type=bool)
                if not self._wheel_prompted and not self._choose_wheel():
                    return
            mode = (1 if self.wheel == 0 else 0) if ctrl else self.wheel
        else:
            mode = 0 if ctrl else self.wheel
        if mode == 0:
            self.accum = 0
            self.zoom((1.10 if classic else 1.15) ** (dy / 120))
            if classic:
                self._show_zoom_tip()
        elif mode in (1, 2):
            bar = self.verticalScrollBar()
            if mode == 2 and (
                (dy > 0 and bar.value() > bar.minimum())
                or (dy < 0 and bar.value() < bar.maximum())
            ):
                bar.setValue(bar.value() - dy)
            else:
                self.accum += dy
                if abs(self.accum) >= 120:
                    self.turn.emit(-1 if self.accum > 0 else 1)
                    self.accum = 0


class SlideTransition(QWidget):
    def __init__(self, parent, previous, current, effect):
        from PySide6.QtCore import QVariantAnimation, QEasingCurve
        import random

        super().__init__(parent)
        self.setObjectName("slideOverlay")
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.setGeometry(parent.rect())
        self.before, self.after, self.effect = previous, current, effect
        self.progress = 0.
        self.tiles = list(range(16 * 10))
        random.shuffle(self.tiles)
        self.motion = QVariantAnimation(self)
        self.motion.setStartValue(0.)
        self.motion.setEndValue(1.)
        self.motion.setDuration(440)
        self.motion.setEasingCurve(QEasingCurve.OutCubic)
        self.motion.valueChanged.connect(self.advance)
        self.motion.finished.connect(self.deleteLater)
        self.show()
        self.motion.start()

    def advance(self, value):
        self.progress = value
        self.update()

    def paintEvent(self, event):
        from PySide6.QtGui import QRegion

        p = QPainter(self)
        p.drawPixmap(0, 0, self.before)
        if self.effect == 5:
            w, h = int(self.width() * self.progress), int(self.height() * self.progress)
            p.drawPixmap(self.width() - w, (self.height() - h) // 2, w, h, self.after)
        else:
            clip = QRegion()
            for n in self.tiles[:round(len(self.tiles) * self.progress)]:
                y, x = divmod(n, 16)
                clip |= QRegion(x * self.width() // 16, y * self.height() // 10,
                                self.width() // 16 + 1, self.height() // 10 + 1)
            if not clip.isEmpty():
                p.setClipRegion(clip)
                p.drawPixmap(0, 0, self.after)
        p.end()


class SlideOrder(QWidget):
    """Expose the existing order setting without changing saved profiles."""
    def __init__(self, order):
        super().__init__()
        self.sequential = QRadioButton("顺序播放")
        self.shuffle = QRadioButton("随机播放")
        self.loop = QCheckBox("循环播放")
        self.reverse = QCheckBox("倒序")
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(14)
        for button in (self.sequential, self.shuffle, self.loop, self.reverse):
            row.addWidget(button)
        row.addStretch()
        self.sequential.toggled.connect(self.reverse.setEnabled)
        self.setValue(order)

    def value(self):
        return 2 if self.shuffle.isChecked() else int(self.reverse.isChecked())

    def setValue(self, order):
        (self.shuffle if order == 2 else self.sequential).setChecked(True)
        self.reverse.setEnabled(order != 2)
        self.reverse.setChecked(order == 1)


class Preferences(QDialog):
    applied = Signal(dict)

    def __init__(self, parent, config, defaults=None):
        super().__init__(parent)
        self.setWindowTitle("偏好设置")
        self.resize(715, min(600, self.screen().availableGeometry().height() - 90))
        layout = QVBoxLayout(self)
        self.tabs = QTabWidget()
        self.tabs.tabBar().hide()
        body = QHBoxLayout()
        body.setSpacing(0)
        self.navigation = QListWidget()
        self.navigation.setObjectName("prefNav")
        self.navigation.setFixedWidth(124)
        body.addWidget(self.navigation)
        body.addWidget(self.tabs, 1)
        layout.addLayout(body, 1)
        self.setObjectName("prefPanel")
        self.setStyleSheet("""
            QListWidget#prefNav {background:#202b37;border:none;outline:0;padding-top:9px}
            QListWidget#prefNav::item {padding:12px 4px 12px 14px;}
            QListWidget#prefNav::item:selected {background:#225958;color:white}
            QTabWidget::pane {border:1px solid #364350}
        """)
        if config.get("classic") and config.get("skin")==0:
            self.setStyleSheet("""
                QDialog#prefPanel,QScrollArea,QScrollArea QWidget {background:white;color:#283d51}
                QDialog#prefPanel {background:#f6f9fc}
                QDialog#prefPanel QPushButton {color:#1e4e76;background:#e6f2ff;padding:7px 12px}
                QDialog#prefPanel QPushButton:hover {background:#cce6ff}
                QDialog#prefPanel QLineEdit,QDialog#prefPanel QSpinBox,QDialog#prefPanel QComboBox {
                    border:1px solid #c6d7e7;background:#f8fbff;color:#1e3850}
                QListWidget#prefNav {background:#f0f6fc;color:#30475c;border:1px solid #dae6f2;outline:0;padding-top:9px}
                QListWidget#prefNav::item {padding:12px 4px 12px 14px;}
                QListWidget#prefNav::item:selected {background:#d9eaff;color:#0061bd;border-left:3px solid #177ce2}
                QTabWidget::pane {border:1px solid #dae6f2;}
                QCheckBox::indicator {border:1px solid #a3b5c8;border-radius:3px;width:14px;height:14px}
                QCheckBox::indicator:checked {background:#0e78dc;border-color:#0e78dc}
                QRadioButton::indicator {background:white;border:1px solid #a3b5c8;border-radius:8px;width:14px;height:14px}
                QRadioButton::indicator:checked {background:#0e78dc;border-color:#0e78dc}
                QCheckBox:disabled {color:#8291a0}
            """)
        forms = []
        for title in ("常规", "看图习惯", "文件关联", "幻灯片", "升级"):
            scroll = QScrollArea()
            scroll.setWidgetResizable(True)
            panel = QWidget()
            scroll.setWidget(panel)
            self.tabs.addTab(scroll, title)
            self.navigation.addItem(title)
            form = QFormLayout(panel)
            form.setContentsMargins(24, 22, 24, 22)
            form.setVerticalSpacing(13)
            forms.append(form)
        self.navigation.currentRowChanged.connect(self.tabs.setCurrentIndex)
        self.tabs.currentChanged.connect(self.navigation.setCurrentRow)
        self.navigation.setCurrentRow(1 if config.get("classic") else 0)
        self.pages = {}
        self.controls = {}
        for key, label, options in [
            ("wheel", "滚轮", ["缩放", "翻页", "长图滚动到底翻页", "禁用"]),
            ("double", "双击图片", ["全屏 / 窗口", "进入图片管理"]),
            ("end", "到达文件夹边界", ["本文件夹循环", "下一个同级文件夹", "停在边界", "询问并可记住选择"]),
            ("order", "幻灯片顺序", ["顺序", "倒序", "随机"]),
            ("effect", "过渡效果", ["淡出", "推入", "扫描", "随机效果", "无效果", "飞入", "马赛克"]),
            ("classic", "经典布局（默认浅色，右上角主菜单）", True),
            ("skin", "窗口配色", ["默认", "深蓝", "森林", "极简黑"]),
            ("multiple", "允许打开多个看图窗口（重启后生效）", True),
            ("unique_save", "另存遇到同名文件时自动重命名", False),
            ("background", "画布背景", ["石墨黑", "纯黑", "浅灰", "护眼绿"]),
            ("interval", "播放间隔", None),
            ("auto", "按 EXIF 方向查看", True),
            ("raw", "读取完整 RAW", True),
            ("thumbs", "显示缩略图", True),
            ("overview", "放大时显示鸟瞰图，可拖动定位", True),
            ("lock_zoom", "锁定缩放比，翻页时保持当前比例", False),
            ("framebar", "显示多帧查看工具", True),
            ("transparent_full", "全屏时图片外透明（点击空白会操作桌面）", False),
            ("pinned", "窗口始终置顶", False),
            ("loading", "翻页时显示加载提示", True),
            ("color", "按嵌入的 ICC 配置转为 sRGB", True),
            ("view_rotation", "仅旋转视图，保存时保持原方向", False),
            ("optimize", "编辑时将长边缩小到 4096 像素以内", False),
            ("pointer", "左右边缘单击翻页", True),
            ("loop", "循环播放", True),
            ("recent", "记录最近打开的文件", True),
            (
                "capture_key",
                "截图快捷键",
                ["Ctrl+Alt+" + chr(65 + i) for i in range(26)],
            ),
            ("global", "启用全局截图快捷键", False),
            ("online_check", "启动时自动检查更新（每天一次）", False),
        ]:
            if key == "order" and config.get("classic"):
                widget = SlideOrder(config[key])
            elif key == "loop" and isinstance(self.controls["order"], SlideOrder):
                self.controls[key] = self.controls["order"].loop
                self.controls[key].setChecked(config[key])
                self.pages[key] = 3
                continue
            elif isinstance(options, list):
                widget = QComboBox()
                widget.addItems(options)
                widget.setCurrentIndex(config[key])
            elif options is None:
                widget = QSpinBox()
                widget.setRange(1, 120)
                widget.setSuffix(" 秒")
                widget.setValue(config[key])
            else:
                widget = QCheckBox()
                widget.setChecked(config.get(key, options))
            page = 0
            if key in ("wheel", "double", "pinned", "view_rotation", "loading",
                       "multiple", "unique_save", "capture_key", "global"):
                page = 1
            elif key in ("order", "effect", "interval", "loop", "background"):
                page = 3
            elif key == "online_check":
                page = 4
            forms[page].addRow(label, widget)
            self.pages[key] = page
            self.controls[key] = widget
        for key in ("overview", "lock_zoom"):
            self.controls[key].setEnabled(self.controls["classic"].isChecked())
            self.controls["classic"].toggled.connect(self.controls[key].setEnabled)
        self.music = QLineEdit(config["music"])
        self.music.setClearButtonEnabled(True)
        self.music.setPlaceholderText("可选，清空即静音")
        line = QHBoxLayout()
        line.addWidget(self.music)
        line.addWidget(button("选择", self.pick))
        forms[3].addRow("幻灯片音乐", line)
        self.sample = QLabel()
        self.sample.setFixedSize(285, 128)
        forms[3].addRow("预览", self.sample)
        self.sample_index = 0
        self.preview_effect()
        forms[3].addRow("", button("播放一次切换", self.preview_effect))
        self.controls["effect"].currentIndexChanged.connect(self.preview_effect)
        self.controls["background"].currentIndexChanged.connect(self.preview_effect)
        from integration import show
        from thumbs_win import show as thumbnails
        note = QLabel("分格式选择默认应用和右键操作，或打开资源管理器缩略图设置。"
                      "系统登记需要单独确认，不受恢复偏好影响。")
        note.setWordWrap(True)
        forms[2].addRow(note)
        forms[2].addRow(button("文件关联、默认应用和变动提醒…", lambda: show(parent)))
        forms[2].addRow(button("缩略图、测试与修复…", lambda: thumbnails(parent)))
        import localdata
        from updates import check
        forms[4].insertRow(0, QLabel(f"千千看图  {localdata.VERSION}    ·    Windows x64"))
        tip = QLabel("检查更新时连接 GitHub，只读取本项目的公开发布信息。"
                     "发现新版本后由你选择是否下载，不会自动运行安装包。")
        tip.setWordWrap(True)
        forms[4].addRow(tip)
        forms[4].addRow(button("立即检查更新…", lambda: check(self)))
        forms[4].addRow(button("检查本地升级包…", lambda: localdata.update(self)))
        row = QHBoxLayout()
        if defaults:
            self.restore_tab = button("恢复本页默认", lambda: self.restore(defaults, self.tabs.currentIndex()))
            self.tabs.currentChanged.connect(lambda page: self.restore_tab.setEnabled(page != 2))
            row.addWidget(self.restore_tab)
            row.addWidget(button("恢复全部默认", lambda: self.restore(defaults)))
        row.addStretch()
        self.actions = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel | QDialogButtonBox.Apply)
        self.actions.accepted.connect(self.accept)
        self.actions.rejected.connect(self.reject)
        self.actions.button(QDialogButtonBox.Apply).clicked.connect(lambda: self.applied.emit(self.values()))
        row.addWidget(self.actions)
        layout.addLayout(row)

    def preview_effect(self):
        import random
        from PySide6.QtCore import QVariantAnimation
        from PySide6.QtWidgets import QGraphicsOpacityEffect
        self.sample_index += 1
        old = self.sample.pixmap()
        for layer in self.sample.findChildren(QWidget, "slideOverlay"):
            layer.hide()
            layer.deleteLater()
        bg = ("#0e1116", "#000000", "#d0d3d6", "#c8dcca")[self.controls["background"].currentIndex()]
        pm = QPixmap(self.sample.size())
        pm.fill(QColor(bg))
        p = QPainter(pm)
        p.setRenderHint(QPainter.Antialiasing)
        sky, hill, sun = (("#8ecbee", "#205377", "#fff3ad") if self.sample_index % 2
                          else ("#ffcc99", "#793e5b", "#fffae5"))
        p.fillRect(45, 6, 195, 116, QColor(sky))
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(sun))
        p.drawEllipse(184 if self.sample_index % 2 else 70, 22, 30, 30)
        p.setClipRect(45, 6, 195, 116)
        p.setBrush(QColor(hill))
        p.drawEllipse(-8, 80, 200, 110)
        p.drawEllipse(125, 60, 176, 153)
        p.end()
        self.sample.setPixmap(pm)
        if not old or old.isNull():
            return
        effect = self.controls["effect"].currentIndex()
        if effect == 3:
            effect = random.choice((0, 1, 2, 5, 6))
        if effect == 4:
            return
        if effect in (5, 6):
            SlideTransition(self.sample, old, pm, effect)
            return
        layer = QLabel(self.sample)
        layer.setObjectName("slideOverlay")
        layer.setAlignment(Qt.AlignLeft | Qt.AlignTop)
        layer.setGeometry(self.sample.rect())
        layer.setPixmap(old)
        layer.show()
        motion = QVariantAnimation(layer)
        motion.setStartValue(0.)
        motion.setEndValue(1.)
        if effect == 0:
            opacity = QGraphicsOpacityEffect(layer)
            layer.setGraphicsEffect(opacity)
            motion.valueChanged.connect(lambda value: opacity.setOpacity(1-value))
        elif effect == 1:
            motion.valueChanged.connect(lambda value: layer.move(-int(pm.width()*value), 0))
        else:
            motion.valueChanged.connect(lambda value: layer.resize(pm.width(), int(pm.height()*(1-value))))
        motion.setDuration(380)
        motion.finished.connect(layer.deleteLater)
        motion.start()

    def restore(self, defaults, page=None):
        for key, w in self.controls.items():
            if page is not None and self.pages[key] != page:
                continue
            if isinstance(w, QComboBox):
                w.setCurrentIndex(defaults[key])
            elif isinstance(w, QCheckBox):
                w.setChecked(defaults[key])
            else:
                w.setValue(defaults[key])
        if page in (None, 3):
            self.music.setText(defaults["music"])

    def pick(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "选择背景音乐", "", "音乐 (*.mp3 *.wav *.wma)"
        )
        if path:
            self.music.setText(path)

    def values(self):
        return dict(
            {
                k: (
                    w.currentIndex()
                    if isinstance(w, QComboBox)
                    else w.isChecked()
                    if isinstance(w, QCheckBox)
                    else w.value()
                )
                for k, w in self.controls.items()
            },
            music=self.music.text(),
        )


class Grab(QDialog):
    """Frozen screen region selector. Escape cancels with no output."""

    def __init__(self, screen):
        super().__init__(
            None, Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool
        )
        self.setGeometry(screen.geometry())
        self.shot = screen.grabWindow(0)
        self.ratio = self.shot.devicePixelRatio()
        self.sample = self.shot.toImage()
        self.image = None
        self.start = None
        self.selection = QRect()
        self.pos = QPoint()
        self.setMouseTracking(True)
        self.setCursor(Qt.CrossCursor)

    def paintEvent(self, e):
        p = QPainter(self)
        p.drawPixmap(0, 0, self.shot)
        p.fillRect(self.rect(), QColor(0, 0, 0, 92))
        if not self.selection.isNull():
            p.setClipRect(self.selection)
            p.drawPixmap(0, 0, self.shot)
            p.setClipping(False)
            p.setPen(QPen(QColor("#70edcd"), 2))
            p.drawRect(self.selection)
        p.fillRect(10, 10, 600, 34, QColor("#19272d"))
        pt = self.pos * self.ratio
        color = self.sample.pixelColor(pt) if self.sample.valid(pt) else QColor("black")
        p.setPen(Qt.white)
        p.drawText(
            24,
            32,
            f"拖动框选    Esc 取消    {round(self.selection.width() * self.ratio)} × {round(self.selection.height() * self.ratio)}      RGB {color.red()}, {color.green()}, {color.blue()}     {color.name()}",
        )
        p.end()

    def mousePressEvent(self, e):
        if e.button() == Qt.RightButton:
            self.reject()
        else:
            self.start = e.position().toPoint()

    def mouseMoveEvent(self, e):
        self.pos = e.position().toPoint()
        if self.start is not None:
            self.selection = (
                QRect(self.start, self.pos).normalized().intersected(self.rect())
            )
        self.update()

    def mouseReleaseEvent(self, e):
        if self.start is None:
            return
        self.mouseMoveEvent(e)
        r = self.selection
        if r.width() > 2 and r.height() > 2:
            px = QRectF(
                r.x() * self.ratio,
                r.y() * self.ratio,
                r.width() * self.ratio,
                r.height() * self.ratio,
            ).toAlignedRect()
            self.image = pillow(self.shot.copy(px).toImage())
            self.accept()
        else:
            self.start = None

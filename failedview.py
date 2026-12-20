"""A navigable error page for files which could not be decoded."""
from functools import partial
from pathlib import Path

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QColor, QIcon, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import QApplication, QMenu, QMessageBox, QPushButton, QToolButton, QWidget

from playback import CLASSIC_STYLE, WHEEL, _choose, _item, _popup, _row
from widgets import icon


def _error_icon():
    pixmap = QPixmap(144, 144)
    pixmap.setDevicePixelRatio(2)
    pixmap.fill(Qt.transparent)
    ink = QColor("#676e76")
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.Antialiasing)
    painter.setPen(Qt.NoPen)
    painter.setBrush(ink)
    painter.drawRoundedRect(0, 0, 72, 72, 2, 2)
    painter.setBrush(Qt.white)
    painter.drawRoundedRect(4, 17, 64, 51, 2, 2)
    painter.setBrush(Qt.NoBrush)
    painter.setPen(QPen(ink, 3.5, Qt.SolidLine, Qt.RoundCap))
    for x in (22, 50):
        painter.drawLine(x - 3, 29, x + 3, 35)
        painter.drawLine(x - 3, 35, x + 3, 29)
    frown = QPainterPath()
    frown.moveTo(19, 55)
    frown.quadTo(36, 45, 53, 55)
    painter.drawPath(frown)
    painter.end()
    return QIcon(pixmap)


class FailedView(QWidget):
    """Keep the failed file's position without inventing a loaded image."""

    def __init__(self, viewer):
        super().__init__()
        self.w = viewer
        self.reason = ""
        self.status = ""
        viewer.stacked.currentChanged.connect(self.page_changed)
        self.setFocusPolicy(Qt.StrongFocus)
        self.badge = QToolButton(self)
        self.badge.setToolButtonStyle(Qt.ToolButtonTextUnderIcon)
        self.badge.setText("图片错误")
        self.badge.setIcon(_error_icon())
        self.badge.setIconSize(QSize(72, 72))
        self.badge.setFixedSize(112, 112)
        self.badge.setStyleSheet("""
            QToolButton { background:white; border:1px solid #ecf0f3;
                          color:#565b62; padding:0; font-size:14px }
            QToolButton:hover { border-color:#5396d7 }
            QToolButton:pressed { background:#e8f3ff }
        """)
        self.badge.setFocusPolicy(Qt.NoFocus)
        self.badge.setAccessibleName("图片错误，重新打开")
        self.badge.setCursor(Qt.PointingHandCursor)
        self.badge.clicked.connect(self.retry)
        self.bar, row = _row(self, "bar")
        self.bar.setStyleSheet(CLASSIC_STYLE)
        item = partial(_item, row)
        item("failedInfo", self.details, "查看错误信息", "info")
        row.addSpacing(36)
        row.addStretch()
        self.wheel = item("failedWheel", self.wheel_menu, "滚轮模式", "wheel")

        def unavailable(name, label, glyph):
            control = item(name, lambda: None, label, glyph)
            control.setEnabled(False)

        unavailable("failedSize", "原始大小", "actual")
        unavailable("failedZoomIn", "放大", "lensPlus")
        unavailable("failedZoomOut", "缩小", "lensMinus")
        row.addSpacing(6)
        self.prev_button = item("failedPrev", lambda: viewer.turn(-1), "上一张  ←", "roundLeft")
        self.next_button = item("failedNext", lambda: viewer.turn(1), "下一张  →", "roundRight")
        row.addSpacing(6)
        unavailable("failedRotateL", "向左旋转", "previousRotation")
        unavailable("failedRotateR", "向右旋转", "rotate")
        item("failedDelete", viewer.trash, "移至回收站  Delete", "trash")
        item("failedPrint", lambda: viewer.batch("print"), "批量排版打印  Ctrl+P", "printer")
        self.more = item("failedMore", self.more_menu, "更多操作", "roundMore")
        row.addStretch()
        unavailable("failedFavorite", "收藏", "heart")
        self.manage_button = item("failedManage", viewer.playback.manage, "图片管理  G", "folder")

    def show_error(self, index, error):
        w = self.w
        w.idx = index
        self.reason = str(error)
        self.badge.setAccessibleDescription(self.reason)
        self.badge.setToolTip("点击或按回车重新打开图片\n← / → 翻页，G 打开图片管理")
        w.stacked.setCurrentWidget(self)
        w.sync()
        self.setFocus()

    def sync(self):
        w = self.w
        name = Path(w.path).name
        w.setWindowTitle(f"{name}  ·  第 {w.idx + 1}/{len(w.paths)} 张   ·   "
                         + QApplication.applicationDisplayName())
        w.statusBar().setVisible(not w.config["classic"] and not w.isFullScreen())
        self.status = f"无法读取 {name}，按回车重试"
        w.statusBar().showMessage(self.status)
        for child in self.bar.findChildren(QPushButton):
            glyph = child.property("viewerSymbol")
            size = 28 if glyph in ("roundLeft", "roundRight") else 19
            child.setIconSize(QSize(size, size))
            color = w.playback.foreground if child.isEnabled() else "#acb3bc"
            child.setIcon(icon(glyph, color, n=max(24, size)))
        self.update()

    def page_changed(self, _index):
        w = self.w
        if self.status and w.stacked.currentWidget() is not self:
            if w.statusBar().currentMessage() == self.status:
                w.statusBar().clearMessage()
            self.status = ""

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.fillRect(event.rect(), self.w.canvas.backgroundBrush())

    def resizeEvent(self, event):
        self.badge.move(self.rect().center() - self.badge.rect().center())
        self.bar.setGeometry(0, self.height() - self.bar.height(), self.width(), self.bar.height())
        super().resizeEvent(event)

    def retry(self):
        self.w.cache.pop(self.w.idx, None)
        self.w.display(self.w.idx, True)

    def details(self):
        info = QMessageBox(self)
        info.setTextFormat(Qt.PlainText)
        info.setWindowTitle("图片错误")
        info.setText(f"无法读取 {self.w.path}\n{self.reason}")
        info.setAttribute(Qt.WA_DeleteOnClose)
        info.open()

    def wheel_menu(self):
        def change(mode):
            self.w.playback.option("wheel", mode)
            self.w.canvas.wheel = mode

        _choose(self.wheel, WHEEL, self.w.config["wheel"], change)

    def more_menu(self):
        menu = QMenu(self.more)
        menu.addAction("重新打开图片    Enter", self.retry)
        menu.addAction("查看错误信息", self.details)
        menu.addSeparator()
        menu.addAction("打开其他图片…", self.w.pick)
        menu.addAction("在资源管理器中定位", self.w.locate)
        menu.addAction("设置…", self.w.preferences)
        _popup(self.more, menu)

    def keyPressEvent(self, event):
        key = event.key()
        if key in (Qt.Key_Return, Qt.Key_Enter):
            self.retry()
        elif key in (Qt.Key_Left, Qt.Key_Right):
            self.w.turn(-1 if key == Qt.Key_Left else 1)
        elif key in (Qt.Key_Home, Qt.Key_End):
            self.w.display(0 if key == Qt.Key_Home else len(self.w.paths) - 1)
        else:
            super().keyPressEvent(event)

    def wheelEvent(self, event):
        delta = event.angleDelta().y()
        mode = self.w.config["wheel"]
        if event.modifiers() & Qt.ControlModifier:
            mode = 1 if self.w.config["classic"] and mode == 0 else 0
        if delta and mode in (1, 2):
            self.w.turn(-1 if delta > 0 else 1)
            event.accept()
        else:
            super().wheelEvent(event)

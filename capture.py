"""Edit a frozen selection and return only its physical pixels on acceptance."""

from PySide6.QtCore import QEvent, QPoint, QPointF, QRect, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QFont, QImage, QPainter, QPen
from PySide6.QtWidgets import (
    QColorDialog, QDialog, QFrame, QHBoxLayout, QInputDialog, QMessageBox, QToolButton,
)

from dialogs import SaveAs
from editor import _draw_stroke, _painter, _pil_image
from widgets import Grab, PATHS, icon

PATHS.update({
    "snapRect": "M2 5h20v14H2Z",
    "snapEllipse": "M2 12a10 8 0 1 0 20 0 10 8 0 1 0-20 0",
    "snapArrow": "M3 21L21 3M11 4l10-1-1 10",
    "snapText": "M5 8V4h14v4M12 4v16M8 20h8",
    "snapUndo": "M3 10l5-5M3 10l5 5M3 10h12a5 5 0 0 1 0 10h-4",
    "snapColor": "M12 2Q4 11 4 14a8 8 0 1 0 16 0Q20 11 12 2Z",
    "snapCancel": "M5 5l14 14M5 19L19 5",
    "snapFinish": "M3 12l6 6L21 5",
})


class CaptureDialog(Grab):
    """The shot belongs to Grab. Coordinates for the editable marks are selection-relative."""

    SWITCH = 12

    def __init__(self, screen):
        super().__init__(screen)
        self.next_screen = None
        self.screens = [screen]
        self.source_screen = screen
        self.ink = QColor("#e43832")
        self.marks = []
        self.points = []
        self.tool = ""
        self.drag = ""
        self.original = QRect()
        self.buttons = {}
        self.bar = QFrame(self)
        self.bar.setObjectName("captureBar")
        self.bar.setStyleSheet("""
            QFrame#captureBar {background:white; border:1px solid #bccbd8; border-radius:3px}
            QToolButton {padding:0; border:0; background:transparent; color:#11629c}
            QToolButton:hover {background:#e5f1ff}
            QToolButton:checked {background:#c6e4ff}
            QToolButton:disabled {background:#f1f4f7}
        """)
        row = QHBoxLayout(self.bar)
        row.setContentsMargins(3, 2, 3, 2)
        row.setSpacing(1)
        for key, title, glyph, callback in (
            ("rect", "矩形", "snapRect", None),
            ("ellipse", "椭圆", "snapEllipse", None),
            ("arrow", "箭头", "snapArrow", None),
            ("pen", "画笔", "edit", None),
            ("text", "文字", "snapText", None),
            ("undo", "撤销  Ctrl+Z", "snapUndo", self.undo),
            ("color", "标注颜色", "snapColor", self.choose_color),
            ("save", "另存为  Ctrl+S", "save", self.save),
            ("cancel", "取消  Esc", "snapCancel", self.reject),
            ("finish", "完成并复制  Enter", "snapFinish", self.accept),
        ):
            b = QToolButton()
            b.setObjectName("snap_" + key)
            b.setAccessibleName(title)
            b.setToolTip(title)
            b.setCursor(Qt.PointingHandCursor)
            b.setFocusPolicy(Qt.NoFocus)
            b.setFixedSize(26, 28)
            fg = {"cancel": "#d53e4b", "finish": "#138668", "color": self.ink.name()}.get(key, "#293d52")
            b.setIcon(icon(glyph, fg))
            b.setIconSize(QSize(18, 18))
            if key == "finish":
                b.setText("完成")
                b.setFixedWidth(60)
                b.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
            if callback is None:
                b.setCheckable(True)
                b.clicked.connect(lambda checked, name=key: self.choose_tool(name if checked else ""))
            else:
                b.clicked.connect(callback)
            self.buttons[key] = b
            row.addWidget(b)
        self.buttons["undo"].setEnabled(False)
        self.bar.adjustSize()
        self.bar.hide()

    def choose_tool(self, name):
        self.tool = name
        for key, b in self.buttons.items():
            if b.isCheckable():
                b.setChecked(key == name)
        self.setCursor(Qt.CrossCursor if name else Qt.SizeAllCursor)

    def choose_color(self):
        color = QColorDialog.getColor(self.ink, self, "标注颜色")
        if color.isValid():
            self.ink = color
            self.buttons["color"].setIcon(icon("snapColor", color.name()))

    def undo(self):
        if self.marks:
            self.marks.pop()
            self.buttons["undo"].setEnabled(bool(self.marks))
            self.update()

    def place_bar(self):
        box = self.selection
        width, height = self.bar.width(), self.bar.height()
        x = max(0, min(box.right() + 1 - width, self.width() - width))
        y = box.bottom() + 3
        if y + height > self.height():
            y = box.top() - height - 2
        if y < 0:
            y = self.height() - height - 2
        self.bar.move(x, max(0, y))
        self.bar.show()

    def pixels(self):
        box = self.selection
        return QRectF(box.x() * self.ratio, box.y() * self.ratio,
                      box.width() * self.ratio, box.height() * self.ratio).toAlignedRect().intersected(
                          self.sample.rect())

    def draw_marks(self, painter):
        painter.setRenderHint(QPainter.Antialiasing)
        for kind, points, ink, text in self.marks:
            if kind == "text":
                painter.setPen(ink)
                font = QFont("Microsoft YaHei UI")
                font.setPixelSize(18)
                painter.setFont(font)
                painter.drawText(QRectF(points[0].x(), points[0].y(), self.width(), self.height()),
                                 Qt.AlignLeft | Qt.AlignTop, text)
            else:
                _draw_stroke(painter, kind, points, 3, ink, False, 1)
        if self.points:
            _draw_stroke(painter, self.tool, self.points, 3, self.ink, False, 1)

    def render_selection(self):
        px = self.pixels()
        if px.isEmpty():
            raise ValueError("请先框选截图区域。")
        copy = self.sample.copy(px).convertToFormat(QImage.Format_RGBA8888)
        if copy.isNull():
            raise ValueError("无法截取选区，请缩小范围后重试。")
        copy.setDevicePixelRatio(1)
        if self.marks:
            with _painter(copy) as p:
                p.translate(self.selection.x() * self.ratio - px.x(), self.selection.y() * self.ratio - px.y())
                p.scale(self.ratio, self.ratio)
                self.draw_marks(p)
        return _pil_image(copy)

    def finish(self, save=False):
        if self.start is not None or self.selection.isEmpty():
            return
        try:
            result = self.render_selection()
            if save:
                dlg = SaveAs(self, result, "")
                try:
                    if dlg.exec() != QDialog.Accepted:
                        return
                finally:
                    dlg.deleteLater()
            self.image = result
            super().accept()
        except (ValueError, MemoryError, OSError) as exc:
            QMessageBox.warning(self, "截图失败", str(exc) or "内存不足，请缩小选区。")

    def save(self):
        self.finish(True)

    def accept(self):
        self.finish()

    def reject(self):
        self.image = None
        super().reject()

    def event(self, event):
        # Consume Tab before Qt uses it for focus navigation. Only the active
        # screen has been captured, and a selection cannot be discarded by a key.
        if (event.type() == QEvent.KeyPress and event.key() in (Qt.Key_Tab, Qt.Key_Backtab)
                and len(self.screens) > 1 and self.source_screen in self.screens):
            if not event.isAutoRepeat() and self.start is None and self.selection.isEmpty():
                i = self.screens.index(self.source_screen)
                step = -1 if event.key() == Qt.Key_Backtab or event.modifiers() & Qt.ShiftModifier else 1
                self.next_screen = self.screens[(i + step) % len(self.screens)]
                self.done(self.SWITCH)
            return True
        return super().event(event)

    def keyPressEvent(self, event):
        if event.modifiers() == Qt.ControlModifier and event.key() == Qt.Key_A:
            if self.start is None and not self.marks:
                self.selection = self.rect()
                self.place_bar()
                self.update()
        elif event.key() in (Qt.Key_Enter, Qt.Key_Return):
            self.accept()
        elif event.modifiers() == Qt.ControlModifier and event.key() == Qt.Key_Z:
            self.undo()
        elif event.modifiers() == Qt.ControlModifier and event.key() == Qt.Key_S:
            self.save()
        else:
            super().keyPressEvent(event)

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.LeftButton and self.selection.contains(event.position().toPoint()):
            self.start = None
            self.points = []
            self.accept()

    def edge(self, point):
        box = self.selection
        if box.isEmpty() or not box.adjusted(-4, -4, 4, 4).contains(point):
            return ""
        h = "l" if abs(point.x() - box.left()) <= 4 else "r" if abs(point.x() - box.right()) <= 4 else ""
        v = "t" if abs(point.y() - box.top()) <= 4 else "b" if abs(point.y() - box.bottom()) <= 4 else ""
        return h + v

    def mousePressEvent(self, event):
        if event.button() == Qt.RightButton:
            self.reject()
            return
        if event.button() != Qt.LeftButton:
            return
        point = event.position().toPoint()
        box = self.selection
        if self.tool and box.contains(point):
            local = event.position() - QPointF(box.topLeft())
            if self.tool == "text":
                text, ok = QInputDialog.getMultiLineText(self, "文字标注", "输入文字")
                if ok and text.strip():
                    self.marks.append(("text", [local], self.ink, text))
                    self.buttons["undo"].setEnabled(True)
                    self.update()
                return
            self.drag = "draw"
            self.points = [local]
        elif edge := self.edge(point):
            self.drag = edge
        elif box.contains(point):
            self.drag = "move"
        else:
            if self.marks:
                return
            self.drag = "new"
            self.selection = QRect()
            self.choose_tool("")
        self.start = point
        self.original = box
        self.bar.hide()

    def mouseMoveEvent(self, event):
        point = self.pos = event.position().toPoint()
        if self.start is None:
            edge = self.edge(point)
            self.setCursor({
                "lt": Qt.SizeFDiagCursor, "rb": Qt.SizeFDiagCursor,
                "lb": Qt.SizeBDiagCursor, "rt": Qt.SizeBDiagCursor,
                "l": Qt.SizeHorCursor, "r": Qt.SizeHorCursor,
                "t": Qt.SizeVerCursor, "b": Qt.SizeVerCursor,
            }.get(edge, Qt.SizeAllCursor if self.selection.contains(point) and not self.tool else Qt.CrossCursor))
        elif self.drag == "new":
            # QRect.normalized() can discard the two endpoints for a reverse drag.
            delta = point - self.start
            self.selection = QRect(min(self.start.x(), point.x()), min(self.start.y(), point.y()),
                                   abs(delta.x()) + 1, abs(delta.y()) + 1).intersected(self.rect())
        elif self.drag == "draw":
            local = event.position() - QPointF(self.selection.topLeft())
            if self.tool == "pen":
                self.points.append(local)
            else:
                self.points[1:] = [local]
        elif self.drag == "move":
            box = self.original.translated(point - self.start)
            box.moveTo(max(0, min(box.x(), self.width() - box.width())),
                       max(0, min(box.y(), self.height() - box.height())))
            self.selection = box
        else:
            box = QRect(self.original)
            if "l" in self.drag:
                box.setLeft(min(point.x(), box.right() - 2))
            if "r" in self.drag:
                box.setRight(max(point.x(), box.left() + 2))
            if "t" in self.drag:
                box.setTop(min(point.y(), box.bottom() - 2))
            if "b" in self.drag:
                box.setBottom(max(point.y(), box.top() + 2))
            self.selection = box.intersected(self.rect())
        self.update()

    def mouseReleaseEvent(self, event):
        if event.button() != Qt.LeftButton or self.start is None:
            return
        self.mouseMoveEvent(event)
        if self.points:
            self.marks.append((self.tool, self.points, self.ink, ""))
            self.points = []
            self.buttons["undo"].setEnabled(True)
        self.start = None
        if self.selection.width() < 3 or self.selection.height() < 3:
            self.selection = QRect()
            return
        self.place_bar()
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.drawPixmap(0, 0, self.shot)
        p.fillRect(self.rect(), QColor(0, 0, 0, 150))
        box = self.selection
        if not box.isEmpty():
            p.save()
            p.setClipRect(box)
            p.drawPixmap(0, 0, self.shot)
            p.translate(box.topLeft())
            self.draw_marks(p)
            p.restore()
            p.setPen(QPen(QColor("#087ce1"), 1))
            p.drawRect(box.adjusted(0, 0, -1, -1))
            p.setBrush(Qt.white)
            for x in (box.left(), box.center().x(), box.right()):
                for y in (box.top(), box.center().y(), box.bottom()):
                    if QPoint(x, y) != box.center():
                        p.drawRect(x - 2, y - 2, 4, 4)
        pt = self.pos * self.ratio
        if self.sample.valid(pt):
            panel = QRect(0, 0, 217, 66)
            at = box.topLeft() if not box.isEmpty() else self.pos + QPoint(18, -12)
            y = at.y() - panel.height() - 2
            if y < 0:
                y = min(at.y() + 14, self.height() - panel.height())
            panel.moveTo(max(0, min(at.x(), self.width() - panel.width())), max(0, y))
            p.fillRect(panel, QColor("#25272a"))
            p.translate(panel.topLeft())
            p.drawImage(QRect(2, 2, 62, 62), self.sample, QRect(pt.x()-7, pt.y()-7, 15, 15))
            p.setPen(Qt.black)
            p.drawLine(2, 33, 63, 33)
            p.drawLine(33, 2, 33, 63)
            p.setPen(Qt.white)
            color = self.sample.pixelColor(pt)
            px = self.pixels()
            hint = "Tab 换屏  Ctrl+A 全选" if len(self.screens) > 1 else "拖动框选    Esc 取消"
            title = f"{px.width()} × {px.height()}" if not box.isEmpty() else hint
            p.drawText(72, 17, title)
            p.drawText(72, 37, f"RGB  {color.red()}, {color.green()}, {color.blue()}")
            p.drawText(72, 56, color.name().upper())
        p.end()

"""Modal, in-memory photo editor. Disk writes belong to the host viewer."""
from __future__ import annotations

import math
from contextlib import contextmanager
from pathlib import Path

from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageOps
from PySide6.QtCore import QPointF, QRectF, QSignalBlocker, Qt, QTimer
from PySide6.QtGui import (
    QBrush, QColor, QFont, QFontMetricsF, QImage, QPainter, QPainterPath,
    QPalette, QPen, QPixmap, QPolygonF, QShortcut,
)
from PySide6.QtWidgets import (
    QButtonGroup, QCheckBox, QColorDialog, QComboBox, QDialog, QFileDialog,
    QFontComboBox, QFormLayout, QFrame, QGridLayout, QHBoxLayout, QLabel,
    QMessageBox, QPlainTextEdit, QPushButton, QScrollArea, QSlider, QSpinBox,
    QStackedWidget, QVBoxLayout, QWidget, QRadioButton, QMenu,
)


MODES = {
    "adjust": "调色", "crop": "裁剪", "resize": "尺寸", "rotate": "旋转",
    "draw": "标注", "text": "文字与水印", "border": "边框",
}
FILTERS = (
    "原始", "自动增强", "通透", "暖阳", "冷调", "复古", "黑白",
    "黑白文档", "反色", "素描", "浮雕", "柔焦", "锐化",
)
BRUSHES = {
    "pen": "画笔", "arrow": "箭头", "line": "直线", "rect": "矩形",
    "ellipse": "椭圆", "mosaic": "马赛克", "blur": "模糊", "eraser": "橡皮擦",
}
RATIOS = {"自由": 0, "原图": None, "1 ∶ 1": 1, "4 ∶ 3": 4 / 3,
          "3 ∶ 4": 3 / 4, "3 ∶ 2": 1.5, "16 ∶ 9": 16 / 9, "9 ∶ 16": 9 / 16}
RGBA = QImage.Format.Format_RGBA8888
RESAMPLE = Image.Resampling
SAMPLING = {"均衡": None, "高质量 · Lanczos": RESAMPLE.LANCZOS,
            "平滑 · 双三次": RESAMPLE.BICUBIC, "像素画 · 最近邻": RESAMPLE.NEAREST,
            "双线性": RESAMPLE.BILINEAR, "区域平均": RESAMPLE.BOX}
HISTORY_BYTES = 192 * 1024 * 1024
MAX_PIXELS = 100_000_000


def classic_dialog(dialog):
    """Shared local palette for classic editing and batch windows."""
    palette = dialog.palette()
    for role, color in (
        (QPalette.Window, "#f7f9fc"), (QPalette.WindowText, "#25384a"),
        (QPalette.Base, "#ffffff"), (QPalette.AlternateBase, "#f4f8fc"),
        (QPalette.Button, "#ffffff"), (QPalette.ButtonText, "#25384a"),
        (QPalette.Text, "#25384a"), (QPalette.PlaceholderText, "#687789"),
        (QPalette.Highlight, "#dceeff"), (QPalette.HighlightedText, "#10477f"),
    ):
        palette.setColor(role, QColor(color))
    for role in (QPalette.Text, QPalette.ButtonText, QPalette.WindowText):
        palette.setColor(QPalette.Disabled, role, QColor("#687789"))
    dialog.setPalette(palette)
    dialog.setStyleSheet("""
        QDialog, QScrollArea, QScrollArea > QWidget > QWidget, QStackedWidget {
            background:#f7f9fc; color:#25384a; }
        QFrame#editPanel, QTabWidget::pane {background:#f7f9fc; border:1px solid #d7e0ea; border-radius:6px;}
        QLabel, QCheckBox, QRadioButton, QGroupBox {color:#25384a;}
        QCheckBox, QRadioButton {background-color:#f7f9fc;}
        QLabel[helpText="true"] {color:#52687b;}
        QPushButton, QComboBox, QSpinBox, QLineEdit, QPlainTextEdit, QDoubleSpinBox {
            background:#fff; color:#25384a; border:1px solid #c4d2e0; padding:5px; border-radius:4px;
            selection-background-color:#dceeff; selection-color:#10477f; }
        QPushButton {padding:6px 9px;}
        QPushButton:hover {background:#e9f4ff; border-color:#79ace4;}
        QPushButton:pressed, QPushButton:checked, QTabBar::tab:selected {
            background:#dceeff; color:#10477f; border-color:#85b6e7;}
        QPushButton#finish {background:#146ac5; color:white; font-weight:600;}
        QPushButton#finish:hover {background:#115ba9;}
        QLineEdit:focus, QSpinBox:focus, QComboBox:focus, QPlainTextEdit:focus {border-color:#2078cb;}
        QPushButton:disabled, QComboBox:disabled, QSpinBox:disabled, QLineEdit:disabled {
            background:#ecf0f5; color:#687789; border-color:#dce3ea;}
        QLabel:disabled, QCheckBox:disabled, QRadioButton:disabled {color:#687789;}
        QAbstractItemView {background:white; color:#25384a; alternate-background-color:#f4f8fc;
            border:1px solid #d4dee9; selection-background-color:#dceeff; selection-color:#10477f;}
        QHeaderView::section, QTableCornerButton::section, QTabBar::tab {
            color:#344a60; background:#edf2f7; padding:5px; border:1px solid #d9e2ec;}
        QTabBar::tab:selected {background:#fff; color:#125fa7; border-bottom:2px solid #1478dc;}
        QScrollBar {background:#edf2f7;} QScrollBar::handle {background:#acbfd1; border-radius:4px;
            min-height:20px; min-width:20px;}
        QScrollBar::handle:hover {background:#819cb6;}
        QSlider::groove:horizontal {height:4px; background:#cdd9e6; border-radius:2px;}
        QSlider::sub-page:horizontal {background:#3985d3; border-radius:2px;}
        QSlider::handle:horizontal {background:#176bc2; width:12px; margin:-4px 0; border-radius:6px;}
        QProgressBar {background:#e6eff8; color:#172e45; text-align:center;}
        QProgressBar::chunk {background:#8dcafa;}
    """)


def _limit(value, lo, hi):
    return min(hi, max(lo, value))


def _check_size(w, h):
    if min(w, h) < 1 or w * h > MAX_PIXELS or max(w, h) > 150_000:
        raise ValueError("输出尺寸超出范围，请将总像素控制在 1 亿以内，最长边不超过 15 万像素。")


def _qimage(image):
    if image.mode != "RGBA":
        image = image.convert("RGBA")
    data = image.tobytes()
    result = QImage(data, image.width, image.height, image.width * 4, RGBA).copy()
    if result.isNull():
        raise ValueError("无法创建画布，请缩小图片后再试。")
    return result


def _pil_image(canvas):
    if canvas.format() != RGBA:
        canvas = canvas.convertToFormat(RGBA)
    return Image.frombytes("RGBA", (canvas.width(), canvas.height()), bytes(canvas.constBits()))


@contextmanager
def _painter(target):
    painter = QPainter(target)
    try:
        painter.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.TextAntialiasing |
                               QPainter.RenderHint.SmoothPixmapTransform)
        yield painter
    finally:
        painter.end()


def color_adjust(image, preset, values):
    """Apply one preset and independent controls without altering transparency."""
    rgb = image.convert("RGB")
    if preset == "自动增强":
        rgb = ImageOps.autocontrast(rgb, cutoff=1, preserve_tone=True)
        rgb = ImageEnhance.Color(rgb).enhance(1.16)
        rgb = rgb.filter(ImageFilter.UnsharpMask(1.5, 80, 3))
    elif preset == "通透":
        rgb = ImageEnhance.Contrast(rgb).enhance(1.15)
        rgb = ImageEnhance.Color(rgb).enhance(1.25)
    elif preset in ("暖阳", "冷调", "复古"):
        colors = {"暖阳": ("#33120e", "#fff1ce", 0.36),
                  "冷调": ("#092340", "#d3fbff", 0.4),
                  "复古": ("#341b12", "#ffe6bb", 0.82)}
        black, white, amount = colors[preset]
        rgb = Image.blend(rgb, ImageOps.colorize(ImageOps.grayscale(rgb), black, white), amount)
    elif preset == "黑白":
        rgb = ImageOps.grayscale(rgb).convert("RGB")
    elif preset == "黑白文档":
        gray = ImageOps.autocontrast(ImageOps.grayscale(rgb), cutoff=1)
        rgb = gray.point(lambda n: 255 if n > 155 else 0).convert("RGB")
    elif preset == "反色":
        rgb = ImageOps.invert(rgb)
    elif preset == "素描":
        lines = ImageOps.grayscale(rgb).filter(ImageFilter.FIND_EDGES)
        rgb = ImageOps.invert(lines).convert("RGB")
    elif preset == "浮雕":
        rgb = ImageOps.grayscale(rgb).filter(ImageFilter.EMBOSS).convert("RGB")
    elif preset == "柔焦":
        rgb = Image.blend(rgb, rgb.filter(ImageFilter.GaussianBlur(3)), 0.6)
    elif preset == "锐化":
        rgb = rgb.filter(ImageFilter.UnsharpMask(2, 160, 2))
    for name, op in (("亮度", ImageEnhance.Brightness), ("对比度", ImageEnhance.Contrast),
                     ("饱和度", ImageEnhance.Color), ("清晰度", ImageEnhance.Sharpness)):
        val = values.get(name, 0)
        if val:
            rgb = op(rgb).enhance(1 + val / 100)
    temperature = values.get("色温", 0)
    if temperature:
        red, green, blue = rgb.split()
        rgb = Image.merge("RGB", (red.point(lambda n: n + temperature * 0.55),
                                  green, blue.point(lambda n: n - temperature * 0.55)))
    shadows, lights = values.get("暗部", 0), values.get("高光", 0)
    if shadows or lights:
        table = [round(n + shadows * (1 - n / 255) ** 3 + lights * (n / 255) ** 3)
                 for n in range(256)]
        rgb = rgb.point([_limit(v, 0, 255) for v in table] * 3)
    rgb.putalpha(image.getchannel("A"))
    return rgb


def _inside_box(a, b, size, ratio=0):
    """Half-open integer pixel bounds, including the rightmost column and last row."""
    w, h = size
    x0, y0 = _limit(round(a.x()), 0, w), _limit(round(a.y()), 0, h)
    x1, y1 = _limit(round(b.x()), 0, w), _limit(round(b.y()), 0, h)
    if ratio:
        width = min(abs(x1 - x0), abs(y1 - y0) * ratio)
        x1 = x0 + (1 if x1 >= x0 else -1) * round(width)
        y1 = y0 + (1 if y1 >= y0 else -1) * round(width / ratio)
    x, right = sorted((x0, x1))
    y, bottom = sorted((y0, y1))
    x, y = min(x, w - 1), min(y, h - 1)
    return x, y, max(x + 1, right), max(y + 1, bottom)


def _mask_corners(image, radius=0, ellipse=False):
    if ellipse or radius > 0:
        mask = Image.new("L", image.size, 0)
        painter = ImageDraw.Draw(mask)
        area = (0, 0, image.width - 1, image.height - 1)
        if ellipse:
            painter.ellipse(area, fill=255)
        else:
            painter.rounded_rectangle(area, radius=radius, fill=255)
        image.putalpha(Image.composite(image.getchannel("A"), Image.new("L", image.size), mask))
    return image


def _draw_stroke(painter, brush, points, width, color, solid, opacity):
    a, b = points[0], points[-1]
    box = QRectF(a, b).normalized()
    painter.save()
    painter.setOpacity(opacity)
    pen = QPen(color, width, Qt.PenStyle.SolidLine,
               Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
    painter.setPen(pen)
    painter.setBrush(color if solid else Qt.BrushStyle.NoBrush)
    if brush in ("pen", "eraser"):
        if brush == "eraser":
            painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_DestinationOut)
        if a == b and len(points) <= 2:
            painter.drawPoint(a)
        else:
            painter.drawPolyline(QPolygonF(points))
    elif brush in ("line", "arrow"):
        delta = b - a
        length = math.hypot(delta.x(), delta.y())
        if brush == "arrow" and length:
            head = min(width * 5 + 4, length * 0.65)
            base = b - delta * (head / length)
            side = QPointF(-delta.y(), delta.x()) * (head / length * 0.45)
            painter.drawLine(a, base)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(color)
            painter.drawPolygon(QPolygonF([b, base + side, base - side]))
        else:
            painter.drawLine(a, b)
    elif brush == "rect":
        painter.drawRect(box)
    elif brush == "ellipse":
        painter.drawEllipse(box)
    elif brush in ("mosaic", "blur"):
        painter.setPen(QPen(QColor("#61d1b2"), 1, Qt.PenStyle.DashLine))
        painter.setBrush(QColor(97, 209, 178, 60))
        painter.drawRect(box)
    painter.restore()


class EditSurface(QWidget):
    """Keeps gestures in original pixel coordinates regardless of preview resolution."""

    def __init__(self, editor):
        super().__init__()
        self.editor = editor
        if editor.direct_resize:
            self.setMinimumSize(205, 146)
        else:
            self.setMinimumSize(260, 200)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        tile = QPixmap(24, 24)
        tile.fill(QColor("#e2e8ef" if editor.classic else "#343a44"))
        with _painter(tile) as p:
            alternate = QColor("#f5f8fb" if editor.classic else "#444b56")
            p.fillRect(0, 0, 12, 12, alternate)
            p.fillRect(12, 12, 12, 12, alternate)
        self.checker = QBrush(tile)
        self.world = (1, 1)
        self.bitmap = QImage()
        self.zoom = None
        self.offset = QPointF()
        self.panning = None
        self.points = []
        self.moving = None
        self.edge = None
        self.crop_start = None
        self.compare = False

    def set_picture(self, image, size=None):
        self.bitmap = _qimage(image)
        self.world = size or image.size
        self.update()
        self._update_fit_peer()

    def _update_fit_peer(self):
        ed = self.editor
        if ed.direct_resize and ed.mode == "resize":
            peer = ed.view if self is ed.before_view else ed.before_view
            peer.update()

    def _fit_scale(self):
        w, h = self.world
        fit = min((self.width() - 28) / w, (self.height() - 28) / h, 16.0)
        return max(0.00001, fit)

    def scale(self):
        if self.zoom is not None:
            return self.zoom
        ed = self.editor
        if ed.direct_resize and ed.mode == "resize":
            # Compare true output dimensions, even when the bitmap is capped at 1280 px.
            return min(ed.before_view._fit_scale(), ed.view._fit_scale())
        return self._fit_scale()

    def origin(self):
        w, h = self.world
        scale = self.scale()
        return self.offset + QPointF((self.width() - w * scale) / 2, (self.height() - h * scale) / 2)

    def point(self, pos):
        return (pos - self.origin()) / self.scale()

    def zoom_to(self, zoom=None, anchor=None):
        if zoom is None or anchor is None:
            self.offset = QPointF()
            self.zoom = zoom
        else:
            pixel = self.point(anchor)
            self.zoom = _limit(zoom, 0.0001, 48.0)
            self.offset += anchor - self.origin() - pixel * self.zoom
        self.update()
        self.editor.update_status()

    def resizeEvent(self, event):
        self._update_fit_peer()
        self.editor.update_status()

    def wheelEvent(self, event):
        self.zoom_to(self.scale() * 1.2 ** (event.angleDelta().y() / 120), event.position())
        event.accept()

    def paintEvent(self, event):
        with _painter(self) as p:
            p.fillRect(self.rect(), self.editor.surface_color)
            if self.bitmap.isNull():
                return
            scale, origin = self.scale(), self.origin()
            w, h = self.world
            area = QRectF(origin.x(), origin.y(), w * scale, h * scale)
            p.fillRect(area, self.checker)
            p.translate(origin)
            p.scale(scale, scale)
            p.setClipRect(QRectF(0, 0, w, h))
            if scale >= 4:
                p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, False)
            p.drawImage(QRectF(0, 0, w, h), self.bitmap)
            if self.compare:
                return
            ed = self.editor
            if ed.mode == "crop" and ed.crop_box is not None:
                x, y, r, b = ed.crop_box
                box = QRectF(x, y, r - x, b - y)
                shade = QPainterPath()
                shade.addRect(QRectF(0, 0, w, h))
                if ed.ellipse.isChecked():
                    shade.addEllipse(box)
                else:
                    shade.addRect(box)
                p.fillPath(shade, QColor(5, 10, 12, 85 if ed.classic else 172))
                p.setPen(QPen(QColor(255, 255, 255, 145), 1 / scale))
                for n in (() if ed.overlay_crop else (1, 2)):
                    xx = x + (r - x) * n / 3
                    yy = y + (b - y) * n / 3
                    p.drawLine(QPointF(xx, y), QPointF(xx, b))
                    p.drawLine(QPointF(x, yy), QPointF(r, yy))
                p.setPen(QPen(QColor("#0b86dd" if ed.classic else "#61d1b2"), 1.5 / scale))
                p.drawRect(box)
                p.setClipping(False)
                p.resetTransform()
                for xx in (x, (x+r)/2, r):
                    for yy in (y, (y+b)/2, b):
                        if xx == (x+r)/2 and yy == (y+b)/2:
                            continue
                        handle = origin + QPointF(xx, yy) * scale
                        p.fillRect(QRectF(handle.x()-3, handle.y()-3, 6, 6),
                                   QColor("#148aea" if ed.classic else "white"))
                if ed.classic:
                    label = f"{r-x} × {b-y}"
                    metrics = p.fontMetrics()
                    width = metrics.horizontalAdvance(label) + 12
                    height = metrics.height() + 3
                    pos = origin + QPointF(x, y) * scale
                    tag = QRectF(_limit(pos.x(), 0, self.width()-width),
                                 max(0, pos.y()-height-3), width, height)
                    p.fillRect(tag, QColor(25, 29, 34, 220))
                    p.setPen(Qt.white)
                    p.drawText(tag, Qt.AlignCenter, label)
            elif ed.mode == "draw" and self.points:
                ed.draw_live(p, self.points)
            elif ed.mode == "text":
                ed.paint_text(p)

    def crop_hit(self, pos):
        if not self.editor.crop_box or self.editor.mode != "crop":
            return None
        x, y, r, b = self.editor.crop_box
        radius = 6 / self.scale()
        if not (x-radius <= pos.x() <= r+radius and y-radius <= pos.y() <= b+radius):
            return None
        def edge(value, lo, hi):
            d1, d2 = abs(value-lo), abs(value-hi)
            return 0 if min(d1, d2) > radius else (-1 if d1 <= d2 else 1)
        return edge(pos.x(), x, r), edge(pos.y(), y, b)

    def mouseDoubleClickEvent(self, event):
        if (self.editor.overlay_crop and event.button() == Qt.LeftButton
                and self.crop_hit(self.point(event.position())) == (0, 0)):
            self.editor.accept()
        else:
            super().mouseDoubleClickEvent(event)

    def keyPressEvent(self, event):
        ed = self.editor
        arrows = {Qt.Key_Left: (-1, 0), Qt.Key_Right: (1, 0),
                  Qt.Key_Up: (0, -1), Qt.Key_Down: (0, 1)}
        if ed.mode == "crop" and ed.crop_box and event.key() in arrows:
            step = 10 if event.modifiers() & Qt.ShiftModifier else 1
            x, y, r, b = ed.crop_box
            dx, dy = arrows[event.key()]
            dx = _limit(dx * step, -x, self.world[0]-r)
            dy = _limit(dy * step, -y, self.world[1]-b)
            ed.set_crop((x+dx, y+dy, r+dx, b+dy))
        else:
            super().keyPressEvent(event)

    def mousePressEvent(self, event):
        if self.compare:
            return
        self.setFocus()
        ed = self.editor
        if event.button() != Qt.MouseButton.LeftButton or ed.mode not in ("crop", "draw", "text"):
            self.panning = event.position()
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
            return
        pos = self.point(event.position())
        hit = self.crop_hit(pos)
        if hit is None and not QRectF(0, 0, *self.world).contains(pos):
            return
        self.points = [pos]
        self.crop_start = event.position() if ed.mode == "crop" else None
        if hit is not None:
            x, y, r, b = ed.crop_box
            dx, dy = hit
            if dx and dy:
                self.points[0] = QPointF(r if dx < 0 else x, b if dy < 0 else y)
            elif dx or dy:
                self.edge = hit, ed.crop_box
            else:
                self.moving = ed.crop_box
        elif ed.mode == "text":
            ed.position_text(pos)
        self.update()

    def mouseMoveEvent(self, event):
        if self.panning is not None:
            self.offset += event.position() - self.panning
            self.panning = event.position()
            self.update()
            if self.editor.mode == "crop":
                self.editor.place_crop_bar()
        elif self.points:
            if self.crop_start is not None:
                if (event.position() - self.crop_start).manhattanLength() < 3:
                    return
                self.crop_start = None
            self._move(self.point(event.position()))
        elif self.editor.mode == "crop":
            hit = self.crop_hit(self.point(event.position()))
            if hit is None:
                self.setCursor(Qt.CrossCursor)
            else:
                dx, dy = hit
                self.setCursor((Qt.SizeFDiagCursor if dx == dy else Qt.SizeBDiagCursor)
                               if dx and dy else Qt.SizeHorCursor if dx else
                               Qt.SizeVerCursor if dy else Qt.SizeAllCursor)

    def drag_edge(self, pos):
        (dx, dy), (x, y, r, b) = self.edge
        # For vertical handles, use the transposed geometry, then map back.
        if dx:
            lo, hi, a, z, size, cross = x, r, y, b, *self.world
            value, direction = round(pos.x()), dx
        else:
            lo, hi, a, z, cross, size = y, b, x, r, *self.world
            value, direction = round(pos.y()), dy
        fixed = lo if direction > 0 else hi
        span = _limit((value-fixed)*direction, 1, size-fixed if direction > 0 else fixed)
        aspect = self.editor.ratio()
        if aspect:
            ratio = aspect if dx else 1 / aspect
            span = min(span, max(1, round(cross * ratio)))
            other = _limit(round(span / ratio), 1, cross)
            a = _limit((a+z-other)//2, 0, cross-other)
            z = a + other
        lo, hi = sorted((fixed, fixed+direction*span))
        return (lo, a, hi, z) if dx else (a, lo, z, hi)

    def _move(self, pos):
        ed = self.editor
        w, h = self.world
        if ed.mode == "crop":
            if self.edge is not None:
                ed.set_crop(self.drag_edge(pos))
            elif self.moving is not None:
                x, y, r, b = self.moving
                delta = pos - self.points[0]
                dx, dy = _limit(round(delta.x()), -x, w - r), _limit(round(delta.y()), -y, h - b)
                ed.set_crop((x + dx, y + dy, r + dx, b + dy))
            else:
                ed.set_crop(_inside_box(self.points[0], pos, (w, h), ed.ratio()))
        elif ed.mode == "draw":
            pos = QPointF(_limit(pos.x(), 0, w), _limit(pos.y(), 0, h))
            if ed.brush not in ("pen", "eraser"):
                del self.points[1:]
            self.points.append(pos)
        elif ed.mode == "text":
            ed.position_text(pos)
        self.update()

    def mouseReleaseEvent(self, event):
        if self.panning is not None:
            self.panning = None
            self.editor.set_cursor()
        elif self.points:
            if self.crop_start is None or (event.position() - self.crop_start).manhattanLength() >= 3:
                self._move(self.point(event.position()))
            points, self.points = self.points, []
            self.moving = None
            self.edge = None
            self.crop_start = None
            if self.editor.mode == "draw":
                self.editor.draw_finish(points)
            self.update()


def _button(text, slot=None):
    btn = QPushButton(text)
    btn.setCursor(Qt.CursorShape.PointingHandCursor)
    btn.setAutoDefault(False)
    if slot:
        btn.clicked.connect(slot)
    return btn


def _spin(lo, hi, value, suffix=""):
    field = QSpinBox()
    field.setRange(lo, hi)
    field.setValue(value)
    field.setSuffix(suffix)
    field.setKeyboardTracking(False)
    field.setMinimumWidth(68)
    return field


def _note(text):
    label = QLabel(text)
    label.setWordWrap(True)
    label.setProperty("helpText", True)
    label.setStyleSheet("padding:4px 0;")
    return label


def _row(*items):
    layout = QHBoxLayout()
    for item in items:
        layout.addWidget(item)
    return layout


class EditorDialog(QDialog):
    def __init__(self, image: Image.Image, parent=None, tool="", *, optimize=False):
        super().__init__(parent)
        self.setWindowTitle("图片编辑")
        self.setWindowFlag(Qt.WindowType.WindowMaximizeButtonHint, True)
        bounds = self.screen().availableGeometry()
        self.resize(min(1190, int(bounds.width() * .9)), min(780, int(bounds.height() * .9)))
        self.setObjectName("photoEditor")
        self.classic = getattr(parent, "config", {}).get("classic", False)
        self.direct_resize = self.classic and tool == "resize"
        self.save_requested = False
        self.surface_color = QColor("#e9eef4" if self.classic else "#0e1116")
        canvas = getattr(parent, "canvas", None)
        self.overlay_crop = bool(tool == "crop" and self.classic and canvas
                                 and canvas.isVisible() and canvas.width() >= 660
                                 and canvas.height() >= 350)
        if self.overlay_crop:
            self.setWindowFlag(Qt.FramelessWindowHint)
            viewport = canvas.viewport()
            self.surface_color = canvas.backgroundBrush().color()
            self.setGeometry(viewport.rect().translated(viewport.mapToGlobal(viewport.rect().topLeft())))
        if self.direct_resize:
            self.resize(min(534, int(bounds.width() * .94)), min(526, int(bounds.height() * .91)))
            self.surface_color = QColor("#eff1f3")
        self.setStyleSheet("""
            QDialog#photoEditor {background:#15191f; color:#e9eef5;}
            QDialog#photoEditor QLabel, QDialog#photoEditor QCheckBox {color:#d9e0e8;}
            QDialog#photoEditor QLabel[helpText="true"] {color:#9fabba;}
            QFrame#editPanel {background:#1b2028; border-radius:8px;}
            QDialog#photoEditor QPushButton {background:#282f39; color:#e0e6ee;
               padding:7px 10px; border-radius:5px; border:1px solid #333d49;}
            QDialog#photoEditor QPushButton:hover {background:#343e4a;}
            QDialog#photoEditor QPushButton:checked {background:#184338; color:#83eed0; border-color:#2d7562;}
            QDialog#photoEditor QPushButton:disabled {color:#74808b; background:#20252d;}
            QDialog#photoEditor QPushButton#finish {background:#61d1b2; color:#0b2622; font-weight:600;}
            QDialog#photoEditor QComboBox, QDialog#photoEditor QSpinBox,
            QDialog#photoEditor QPlainTextEdit {background:#10151b; color:#ecf2f8;
               padding:4px; border:1px solid #343e49; border-radius:4px;}
            QDialog#photoEditor QSlider::groove:horizontal {height:4px; background:#3a4552; border-radius:2px;}
            QDialog#photoEditor QSlider::sub-page:horizontal {background:#479881; border-radius:2px;}
            QDialog#photoEditor QSlider::handle:horizontal {background:#61d1b2; width:12px;
               margin:-4px 0; border-radius:6px;}
        """)
        if self.classic:
            classic_dialog(self)
        if self.direct_resize:
            self.setStyleSheet(self.styleSheet() + """
                QDialog#photoEditor QSpinBox, QDialog#photoEditor QComboBox {padding:3px 4px}
                QDialog#photoEditor QPushButton {padding:5px 10px}
                QDialog#photoEditor QPushButton#toolLink {background:transparent; border:0;
                    padding:2px 4px; color:#146ac5;}
                QDialog#photoEditor QPushButton#toolLink:hover {background:#e1effd}
            """)
        # An unchanged result must retain the caller's image identity, even
        # when the working canvas has been reduced for editing.
        self.result_image = image
        self.original = self.current = image.convert("RGBA")
        self.reduced = optimize and max(image.size) > 4096
        if self.reduced:
            self.original.thumbnail((4096, 4096), RESAMPLE.LANCZOS)
        self.undo_stack, self.redo_stack = [], []
        self.mode = ""
        self.updating = True
        self.crop_box = None
        self._initial_crop = None
        self._resize_base = None
        self.text_logo = None
        self.text_origin = None
        self.preview_timer = QTimer(self, singleShot=True, interval=70)
        self.preview_timer.timeout.connect(self.preview)
        self.view = EditSurface(self)
        self._build_layout()
        self._reset_values()
        self.updating = False
        self.set_mode(tool or "adjust")
        if tool == "crop":
            # Direct crop opens with a centered selection. Entering another tool
            # or clicking the crop tab later must never silently crop the image.
            w, h = self.current.size
            dx, dy = w // 6, h // 6
            if dx or dy:
                self.set_crop((dx, dy, w - dx, h - dy))
                self._initial_crop = self.crop_box
            if self.overlay_crop:
                zoom = canvas.transform().m11()
                if not self.reduced and zoom * w <= canvas.width() and zoom * h <= canvas.height()-50:
                    self.view.zoom_to(zoom)
                self.view.setFocus()
        elif tool == "resize":
            self.width_px.setFocus()
            self.width_px.selectAll()
        for key, slot in (("Ctrl+Z", self.undo), ("Ctrl+Y", self.redo),
                          ("Ctrl+Shift+Z", self.redo), ("Ctrl+Return", self.apply),
                          ("Ctrl+0", self.view.zoom_to), ("Ctrl+1", lambda: self.view.zoom_to(1))):
            QShortcut(key, self).activated.connect(slot)

    def use_full_size(self):
        if not self.reduced:
            return
        if (self.undo_stack or self.redo_stack or self.current is not self.original
                or (self.pending() and self._initial_crop is None)):
            if QMessageBox.question(
                self, "按原图尺寸编辑", "重新从原图开始将清除本次缩小编辑的修改和撤销记录。继续吗？",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No
            ) != QMessageBox.Yes:
                return
        try:
            _check_size(*self.result_image.size)
            original = self.result_image.convert("RGBA")
        except (MemoryError, ValueError, OSError) as exc:
            QMessageBox.warning(self, "无法按原图编辑", str(exc) or "可用内存不足。")
            return
        self.preview_timer.stop()
        self.reduced = False
        self.original = self.current = original
        self.undo_stack.clear()
        self.redo_stack.clear()
        self.full_size.hide()
        self.reduction_notice.hide()
        self.view.zoom_to()
        self.reset_draft()
        if self.mode == "crop":
            w, h = original.size
            self.set_crop((w // 6, h // 6, w - w // 6, h - h // 6))
            self._initial_crop = self.crop_box

    def _build_layout(self):
        root = QVBoxLayout(self)
        root.setSpacing(12)
        if self.direct_resize:
            root.setContentsMargins(14, 10, 14, 11)
            root.setSpacing(7)
        if self.overlay_crop:
            root.setContentsMargins(0, 0, 0, 0)
            root.setSpacing(0)
        tools = QHBoxLayout()
        tools.setSpacing(5)
        self.modes = {}
        self.pages = QStackedWidget()
        for key, name in MODES.items():
            btn = _button(name, lambda checked=False, k=key: self.set_mode(k))
            btn.setCheckable(True)
            self.modes[key] = btn
            tools.addWidget(btn)
            page = QWidget()
            layout = QVBoxLayout(page)
            layout.setContentsMargins(2, 5, 6, 2)
            layout.setSpacing(11)
            getattr(self, "_build_" + key)(layout)
            layout.addStretch(1)
            self.pages.addWidget(page)
        tools.addStretch()
        compare = _button("按住看原图")
        compare.pressed.connect(lambda: self.show_original(True))
        compare.released.connect(lambda: self.show_original(False))
        tools.addWidget(compare)
        if self.direct_resize or self.overlay_crop:
            self.all_tools = QWidget(self)
            self.all_tools.setLayout(tools)
            self.all_tools.hide()
        else:
            root.addLayout(tools)
        if self.reduced:
            w, h = self.result_image.size
            ew, eh = self.original.size
            notice = _note(
                f"缩小编辑　原图 {w} × {h} → 编辑副本 {ew} × {eh} 像素。"
                "修改后将返回缩小的副本，未修改时保留原图。"
            )
            notice.setStyleSheet(("color:#794700; background:#fff3d9;" if self.classic
                                  else "color:#ffdc95; background:#322c22;")
                                 + "padding:6px 10px; border-radius:4px;")
            self.reduction_notice = notice
            self.full_size = _button("按原图尺寸编辑", self.use_full_size)
            self.full_size.setToolTip("以原图分辨率重新开始本次编辑，可能占用更多内存")
            warning = QHBoxLayout()
            warning.addWidget(notice, 1)
            warning.addWidget(self.full_size)
            root.addLayout(warning)
        mid = QHBoxLayout()
        root.addLayout(mid, 1)
        self.before_pane = QWidget()
        self.before_view = EditSurface(self)
        self.before_view.compare = True
        self.before_view.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.before_view.setFocusPolicy(Qt.NoFocus)
        self.before_info, self.after_info = QLabel(), QLabel()
        for label in (self.before_info, self.after_info):
            label.setAlignment(Qt.AlignCenter)
            label.setTextFormat(Qt.PlainText)
            label.setWordWrap(True)
            label.setStyleSheet(("background:#e9f1fa; color:#25384a;" if self.classic
                                 else "background:#212932;") + "border-radius:5px; padding:6px;")
            if self.direct_resize:
                label.setStyleSheet("background:#5b6570;color:white;padding:6px 3px;")
                label.setFixedHeight(2 * label.fontMetrics().lineSpacing() + 16)
        before = QVBoxLayout(self.before_pane)
        before.setContentsMargins(0, 0, 0, 0)
        before.addWidget(self.before_view, 1)
        before.addWidget(self.before_info)
        self.before_pane.hide()
        self.after_info.hide()
        mid.addWidget(self.before_pane, 1)
        after = QVBoxLayout()
        after.addWidget(self.view, 1)
        after.addWidget(self.after_info)
        mid.addLayout(after, 1)
        if self.direct_resize:
            before.setSpacing(0)
            after.setSpacing(0)
            mid.setSpacing(10)
        panel = QFrame()
        panel.setObjectName("editPanel")
        panel.setFixedWidth(314)
        right = QVBoxLayout(panel)
        right.setContentsMargins(12, 12, 12, 12)
        scroll = QScrollArea()
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setWidgetResizable(True)
        scroll.setWidget(self.pages)
        scroll.setStyleSheet("QScrollArea, QScrollArea > QWidget > QWidget {background:transparent;}")
        right.addWidget(scroll, 1)
        self.panel_tip = _note("切换工具或完成编辑会应用当前预览。")
        right.addWidget(self.panel_tip)
        self.discard = _button("重置本步", self.reset_draft)
        self.apply_button = _button("应用本步", self.apply)
        right.addLayout(_row(self.discard, self.apply_button))
        if self.direct_resize:
            panel.setParent(self)
            panel.hide()
            resize_panel = self.pages.widget(list(MODES).index("resize"))
            self.pages.removeWidget(resize_panel)
            root.addWidget(resize_panel)
            resize_panel.show()
            self.panel_tip.setTextFormat(Qt.PlainText)
            root.addWidget(self.panel_tip)
        else:
            mid.addWidget(panel)
            if self.overlay_crop:
                panel.hide()
        bottom = QHBoxLayout()
        self.undo_button = _button("撤销", self.undo)
        self.redo_button = _button("重做", self.redo)
        self.undo_button.setToolTip("Ctrl+Z")
        self.redo_button.setToolTip("Ctrl+Y")
        self.status = QLabel()
        self.status.setMinimumWidth(80)
        self.restore_button = _button("恢复原图", self.restore)
        finish = _button("完成编辑", self.accept)
        finish.setObjectName("finish")
        if self.direct_resize:
            for item in (self.status, self.undo_button, self.redo_button, self.restore_button):
                item.setParent(self)
                item.hide()
            extra = _button("更多 ▾")
            extra.setObjectName("toolLink")
            menu = QMenu(extra)
            for item in (self.undo_button, self.redo_button, self.restore_button):
                action = menu.addAction(item.text(), item.click)
                menu.aboutToShow.connect(lambda a=action, b=item: a.setEnabled(b.isEnabled()))
            menu.addSeparator()
            menu.addAction("适应窗口", lambda: self.view.zoom_to())
            menu.addAction("实际大小", lambda: self.view.zoom_to(1))
            menu.addAction("估算原格式大小", self.estimate_size)
            extra.clicked.connect(lambda: menu.exec(extra.mapToGlobal(extra.rect().bottomLeft())))
            bottom.addWidget(extra)
            bottom.addStretch()
            finish.setText("应用尺寸")
            bottom.addWidget(finish)
            self.save_button = _button("保存", self.request_save)
            self.save_button.setToolTip("应用尺寸并请求写回原图。确认后写入并保留备份。")
            bottom.addWidget(self.save_button)
            bottom.addWidget(_button("另存为其他格式…", self.save_copy))
            bottom.addWidget(_button("取消", self.reject))
        else:
            if self.overlay_crop:
                options = _button("裁剪设置")
                options.setCheckable(True)
                options.toggled.connect(panel.setVisible)
                bottom.addWidget(options)
                self.crop_options = options
            for item in (self.undo_button, self.redo_button, self.restore_button,
                         _button("适应", lambda: self.view.zoom_to()),
                         _button("1:1", lambda: self.view.zoom_to(1)), self.status):
                bottom.addWidget(item)
            bottom.addStretch()
            bottom.addWidget(_button("取消", self.reject))
            bottom.addWidget(finish)
        root.addLayout(bottom)
        if not (self.direct_resize or self.overlay_crop):
            root.addWidget(_note("滚轮缩放，按住中键或右键拖动画布。编辑结果会返回看图窗口，另存后才会写入文件。"))

    def request_save(self):
        if not self.direct_resize or not self.save_button.isEnabled():
            return
        self.accept()
        self.save_requested = self.result() == QDialog.Accepted

    def _slider(self, layout, label, lo, hi, value, slot, suffix=""):
        slider = QSlider(Qt.Orientation.Horizontal)
        slider.setRange(lo, hi)
        slider.setValue(value)
        spin = _spin(lo, hi, value, suffix)
        spin.setFixedWidth(90)
        slider.valueChanged.connect(spin.setValue)
        spin.valueChanged.connect(slider.setValue)
        spin.valueChanged.connect(slot)
        layout.addLayout(_row(QLabel(label), slider, spin))
        return spin

    def _color(self, value):
        btn = _button("")

        def set_color(color):
            if not color.isValid():
                return
            btn.setProperty("color", color)
            btn.setText("颜色    " + color.name().upper())
            fg = "#15191f" if color.lightness() > 150 else "#ffffff"
            btn.setStyleSheet(f"QDialog#photoEditor QPushButton {{background:{color.name()}; color:{fg};}}")
            self.changed()

        set_color(QColor(value))
        btn.clicked.connect(lambda: set_color(QColorDialog.getColor(btn.property("color"), self, "选择颜色")))
        return btn

    def _build_adjust(self, layout):
        self.preset = QComboBox()
        self.preset.addItems(FILTERS)
        self.preset.currentIndexChanged.connect(self.changed)
        layout.addWidget(QLabel("效果预设"))
        layout.addWidget(self.preset)
        layout.addWidget(_button("一键美化", lambda: self.preset.setCurrentText("自动增强")))
        layout.addSpacing(6)
        self.controls = {}
        for title in ("亮度", "对比度", "饱和度", "清晰度", "色温", "暗部", "高光"):
            self.controls[title] = self._slider(layout, title, -100, 100, 0, self.changed)
        layout.addWidget(_note("大图使用缩略预览，应用时按当前画布尺寸处理。"))

    def _build_crop(self, layout):
        layout.addWidget(QLabel("裁剪比例"))
        self.crop_ratio = QComboBox()
        self.crop_ratio.addItems(RATIOS.keys())
        self.crop_ratio.currentIndexChanged.connect(self.center_crop)
        layout.addWidget(self.crop_ratio)
        self.ellipse = QCheckBox("椭圆裁剪，四角透明")
        self.ellipse.toggled.connect(self.changed)
        layout.addWidget(self.ellipse)
        grid = QGridLayout()
        self.crop_fields = []
        for i, title in enumerate(("左", "上", "宽", "高")):
            spin = _spin(0 if i < 2 else 1, 150000, int(i >= 2))
            spin.valueChanged.connect(lambda _, n=i: self.edit_crop(n))
            grid.addWidget(QLabel(title), i // 2, (i % 2) * 2)
            grid.addWidget(spin, i // 2, (i % 2) * 2 + 1)
            self.crop_fields.append(spin)
        layout.addLayout(grid)
        layout.addWidget(_button("居中选取", self.center_crop))
        self.crop_preview_btn = _button("预览裁剪", self.preview_crop)
        self.crop_export_btn = _button("另存为…", self.save_crop)
        layout.addLayout(_row(self.crop_preview_btn, self.crop_export_btn))
        layout.addWidget(_note("拖动边线或四角调整大小，框内拖动可平移。方向键微调 1 像素，按住 Shift 微调 10 像素。"))
        self.crop_bar = QFrame(self.view)
        self.crop_bar.setObjectName("cropActions")
        self.crop_bar.setStyleSheet("""
            QFrame#cropActions {background:#21252a;border-radius:4px}
            QFrame#cropActions QPushButton {padding:4px 7px;background:transparent;border:none;color:white}
            QFrame#cropActions QPushButton:hover {background:#355d84}
        """)
        actions = QHBoxLayout(self.crop_bar)
        actions.setContentsMargins(4, 3, 4, 3)
        actions.setSpacing(2)
        for title, callback, glyph in (("预览", self.preview_crop, "fit"),
                                       ("另存为", self.save_crop, "save"),
                                       ("取消", self.reject, ""), ("完成", self.accept, "")):
            btn = _button(title, callback)
            if self.classic and glyph:
                from widgets import icon
                btn.setIcon(icon(glyph, "#ffffff", 14))
            actions.addWidget(btn)
        self.crop_bar.hide()

    def place_crop_bar(self):
        bar = self.crop_bar
        if self.mode != "crop" or self.crop_box is None or self.view.compare:
            bar.hide()
            return
        bar.adjustSize()
        _, top, right, bottom = self.crop_box
        origin, zoom = self.view.origin(), self.view.scale()
        x = round(origin.x() + right * zoom) - bar.width()
        y = round(origin.y() + bottom * zoom) + 4
        if y + bar.height() > self.view.height():
            y = round(origin.y() + top * zoom) - bar.height() - 4
        bar.move(_limit(x, 0, self.view.width() - bar.width()),
                 _limit(y, 0, self.view.height() - bar.height()))
        bar.show()
        bar.raise_()

    def save_crop(self):
        if self.mode != "crop":
            return
        self.save_copy()

    def save_copy(self):
        from dialogs import SaveAs

        parent = self.parentWidget()
        try:
            result = self._render(self.current)
            source = getattr(parent, "path", "")
            photo = getattr(parent, "photo", None)
            dialog = SaveAs(self, result, source, getattr(photo, "frames", 1),
                            resize_export=self.direct_resize and getattr(parent, "config", {}).get("classic", False))
            dialog.unique_save = getattr(parent, "config", {}).get("unique_save", False)
            if self.direct_resize:
                dialog.quality.setValue(self.output_quality())
            try:
                if dialog.exec() == QDialog.Accepted:
                    self.panel_tip.setText("已另存为 " + dialog.result_path)
                    self.panel_tip.setToolTip(dialog.result_path)
                    if self.direct_resize and getattr(parent, "config", {}).get("classic"):
                        # Keep viewing the source. Saving a copy does not edit it.
                        QDialog.reject(self)
            finally:
                dialog.debounce.stop()
                dialog.deleteLater()
        except (MemoryError, ValueError, OSError) as exc:
            QMessageBox.warning(self, "无法另存图片", str(exc) or "请尝试较小的尺寸。")

    def preview_crop(self):
        from images import qimage

        if self.mode != "crop":
            return
        try:
            result = self._render(self.current)
            size = result.size
            result.thumbnail((min(890, int(self.width()*.82)), min(560, int(self.height()*.72))),
                             RESAMPLE.LANCZOS)
        except (MemoryError, ValueError, OSError) as exc:
            QMessageBox.warning(self, "无法预览", str(exc) or "请尝试较小的选区。")
            return
        dlg = QDialog(self)
        dlg.setWindowTitle(f"裁剪预览  ·  {size[0]} × {size[1]}")
        box = QVBoxLayout(dlg)
        label = QLabel()
        label.setAlignment(Qt.AlignCenter)
        label.setPixmap(QPixmap.fromImage(qimage(result)))
        box.addWidget(label, 1)
        def cancel():
            dlg.reject()
            self.reject()

        box.addLayout(_row(_button("返回", dlg.reject), _button("另存为…", self.save_crop),
                           _button("取消", cancel),
                           _button("完成", dlg.accept)))
        try:
            if dlg.exec() == QDialog.Accepted:
                self.accept()
        finally:
            dlg.deleteLater()

    def output_quality(self):
        return 75 if self.direct_resize and self.small_file.isChecked() else 92

    def _build_resize(self, layout):
        if self.direct_resize:
            self._quick_size_controls(layout)
            return
        layout.addWidget(QLabel("输出尺寸"))
        self.width_px = _spin(1, 150000, 1, " px")
        self.height_px = _spin(1, 150000, 1, " px")
        self.width_px.valueChanged.connect(lambda: self.sync_size(True))
        self.height_px.valueChanged.connect(lambda: self.sync_size(False))
        form = QFormLayout()
        form.addRow("宽度", self.width_px)
        form.addRow("高度", self.height_px)
        layout.addLayout(form)
        self.lock = QCheckBox("保持原图比例")
        self.lock.setChecked(True)
        self.lock.toggled.connect(lambda: self.sync_size(True))
        layout.addWidget(self.lock)
        self.percent = _spin(1, 2000, 100, "%")
        self.percent.setAccessibleName("按比例放大缩小")
        self.percent.setFixedWidth(86)
        self.percent_slider = QSlider(Qt.Horizontal)
        self.percent_slider.setAccessibleName("缩放比例")
        self.percent_slider.setRange(1, 200)
        self.percent_slider.setValue(100)
        self.percent_slider.valueChanged.connect(self.percent.setValue)
        self.percent.valueChanged.connect(self.scale_size)
        layout.addLayout(_row(QLabel("等比缩放"), self.percent_slider, self.percent))
        size_row = QGridLayout()
        for i, pct in enumerate((25, 50, 100, 200)):
            btn = _button(f"{pct}%", lambda _, n=pct: self.scale_size(n))
            size_row.addWidget(btn, i // 2, i % 2)
        layout.addLayout(size_row)
        self.common_sizes = QComboBox()
        self.common_sizes.setAccessibleName("常用尺寸")
        self.common_sizes.currentIndexChanged.connect(self.choose_size)
        layout.addWidget(self.common_sizes)
        self.sampling = QComboBox()
        self.sampling.addItems(list(SAMPLING))
        self.sampling.setCurrentIndex(1)
        self.sampling.currentIndexChanged.connect(self.changed)
        layout.addWidget(self.sampling)
        layout.addWidget(_button("另存为其他格式…", self.save_copy))
        layout.addWidget(_note("尺寸单位为像素。放大不会增加原图细节。"))

    def _quick_size_controls(self, layout):
        layout.setSpacing(6)
        self.pixel_mode = QRadioButton("修改图片尺寸")
        self.pixel_mode.setChecked(True)
        self.preset_mode = QRadioButton("常用尺寸")
        self.size_modes = QButtonGroup(self)
        self.size_modes.addButton(self.pixel_mode)
        self.size_modes.addButton(self.preset_mode)
        self.width_px = _spin(1, 150000, 1, " 像素")
        self.height_px = _spin(1, 150000, 1, " 像素")
        self.width_px.valueChanged.connect(lambda: self.sync_size(True))
        self.height_px.valueChanged.connect(lambda: self.sync_size(False))
        self.lock = QCheckBox("锁定比例")
        self.lock.setChecked(True)
        self.lock.toggled.connect(lambda: self.sync_size(True))
        self.percent = _spin(1, 2000, 100, "%")
        self.percent.setAccessibleName("按比例放大缩小")
        self.percent_slider = QSlider(Qt.Horizontal)
        self.percent_slider.setAccessibleName("缩放比例")
        self.percent_slider.setRange(1, 200)
        self.percent_slider.setValue(100)
        self.percent_slider.valueChanged.connect(self.percent.setValue)
        self.percent.valueChanged.connect(self.scale_size)
        self.common_sizes = QComboBox()
        self.common_sizes.setAccessibleName("常用尺寸")
        self.common_sizes.currentIndexChanged.connect(self.choose_size)
        self.common_sizes.setEnabled(False)
        self.sampling = QComboBox()
        self.sampling.addItems(list(SAMPLING))
        self.sampling.setToolTip("均衡模式下，宽高均缩至四分之一及以下时采用双线性抗锯齿，其他尺寸使用 Lanczos。")
        self.sampling.currentIndexChanged.connect(self.changed)
        self.small_file = QRadioButton("体积较小（分享）")
        self.high_quality = QRadioButton("质量较好（浏览）")
        self.qualities = QButtonGroup(self)
        for choice in (self.small_file, self.high_quality):
            self.qualities.addButton(choice)
        self.high_quality.setChecked(True)
        self.small_file.toggled.connect(self.changed)
        self.small_file.setToolTip("另存 JPEG 等有损格式时，默认质量为 75%")
        self.high_quality.setToolTip("另存 JPEG 等有损格式时，默认质量为 92%")
        ext = Path(getattr(self.parentWidget(), "path", "") or "").suffix.lower()
        if ext in (".png", ".bmp", ".tif", ".tiff"):
            for choice in (self.small_file, self.high_quality):
                choice.setEnabled(False)
                choice.setToolTip("当前格式使用无损编码。另存为 JPEG 等格式时可单独设置质量。")
        grid = QGridLayout()
        grid.setVerticalSpacing(4)
        grid.setHorizontalSpacing(10)
        grid.setColumnStretch(2, 1)
        grid.setColumnStretch(3, 1)
        grid.addWidget(self.pixel_mode, 0, 0)
        grid.addWidget(QLabel("宽"), 0, 1)
        grid.addWidget(self.width_px, 0, 2)
        grid.addWidget(QLabel("高"), 1, 1)
        grid.addWidget(self.height_px, 1, 2)
        grid.addWidget(self.lock, 0, 3, 2, 1)
        grid.addLayout(_row(QLabel("按比例放大缩小"), self.percent_slider, self.percent), 2, 1, 1, 3)
        grid.addWidget(self.preset_mode, 3, 0)
        grid.addWidget(self.common_sizes, 3, 1, 1, 2)
        grid.addWidget(self.sampling, 3, 3)
        grid.addWidget(QLabel("图片保存方式"), 4, 0)
        grid.addWidget(self.small_file, 4, 1, 1, 2)
        grid.addWidget(self.high_quality, 4, 3)
        layout.addLayout(grid)
        self.pixel_mode.toggled.connect(self.switch_size_mode)

    def switch_size_mode(self, custom):
        self.common_sizes.setEnabled(not custom)
        for field in (self.width_px, self.height_px, self.lock, self.percent, self.percent_slider):
            field.setEnabled(custom)
        if self.updating:
            return
        if not custom:
            self._manual_size = self.width_px.value(), self.height_px.value(), self.percent.value()
            if self.common_sizes.currentIndex() < 1:
                self.common_sizes.setCurrentIndex(1)
            else:
                self.choose_size(self.common_sizes.currentIndex())
        elif self._manual_size:
            w, h, percent = self._manual_size
            with QSignalBlocker(self.width_px), QSignalBlocker(self.height_px):
                self.width_px.setValue(w)
                self.height_px.setValue(h)
            self._show_percent(percent)
            self.changed()

    def estimate_size(self):
        from dialogs import size_label
        from images import encode

        ext = Path(getattr(self.parentWidget(), "path", "") or "").suffix[1:].lower()
        self.preview()
        if ext not in ("jpg", "jpeg", "png", "bmp", "webp", "tif", "tiff"):
            self.panel_tip.setText("请打开另存窗口选择输出格式后查看预计大小。")
            return
        try:
            result = self._render(self.current) if self.pending() else self.current
            length = len(encode(result, ext, self.output_quality()))
            self.after_info.setText(f"修改后 · 预计 {size_label(length)}\n{ext.upper()}   "
                                    f"{result.width} × {result.height} px")
        except (OSError, ValueError, MemoryError) as exc:
            QMessageBox.warning(self, "无法估算大小", str(exc) or "内存不足。")

    def _build_rotate(self, layout):
        layout.addWidget(QLabel("快速旋转"))
        trans = Image.Transpose
        for first, second in ((("向左 90°", trans.ROTATE_90), ("向右 90°", trans.ROTATE_270)),
                              (("水平翻转", trans.FLIP_LEFT_RIGHT), ("垂直翻转", trans.FLIP_TOP_BOTTOM))):
            layout.addLayout(_row(*[_button(name, lambda _, t=op: self.transpose(t))
                                    for name, op in (first, second)]))
        layout.addSpacing(10)
        self.angle = self._slider(layout, "顺时针", -180, 180, 0, self.changed, "°")
        self.expand = QCheckBox("自动扩展画布")
        self.expand.setChecked(True)
        self.expand.toggled.connect(self.changed)
        layout.addWidget(self.expand)
        layout.addWidget(_note("快速旋转立即生效。精细旋转可用来校正地平线，空白区域保留透明。"))

    def _build_draw(self, layout):
        layout.addWidget(QLabel("画笔与形状"))
        self.brush_group = QButtonGroup(self)
        self.brushes = {}
        grid = QGridLayout()
        for i, (key, name) in enumerate(BRUSHES.items()):
            btn = _button(name, self.brush_changed)
            btn.setCheckable(True)
            self.brush_group.addButton(btn)
            self.brushes[key] = btn
            grid.addWidget(btn, i // 2, i % 2)
        layout.addLayout(grid)
        self.ink = self._color("#ff5b4d")
        layout.addWidget(self.ink)
        self.thickness = self._slider(layout, "粗细", 1, 300, max(2, min(self.current.size) // 160), self.changed)
        self.opacity = self._slider(layout, "不透明", 1, 100, 100, self.changed, "%")
        self.fill = QCheckBox("填充矩形或椭圆")
        layout.addWidget(self.fill)
        self.brush_tip = _note("")
        layout.addWidget(self.brush_tip)
        self.brushes["pen"].setChecked(True)
        self.brush_changed()

    def _build_text(self, layout):
        self.text = QPlainTextEdit()
        self.text.setFixedHeight(72)
        self.text.setPlaceholderText("输入文字，可换行")
        self.text.textChanged.connect(self.changed)
        layout.addWidget(self.text)
        self.font_box = QFontComboBox()
        self.font_box.setCurrentFont(QFont("Microsoft YaHei UI"))
        self.font_box.currentFontChanged.connect(self.changed)
        layout.addWidget(self.font_box)
        self.bold = QCheckBox("加粗")
        self.shadow = QCheckBox("阴影")
        self.shadow.setChecked(True)
        self.tile_text = QCheckBox("平铺")
        for flag in (self.bold, self.shadow, self.tile_text):
            flag.toggled.connect(self.changed)
        layout.addLayout(_row(self.bold, self.shadow, self.tile_text))
        self.text_color = self._color("#ffffff")
        layout.addWidget(self.text_color)
        self.font_px = self._slider(layout, "字号", 1, 4096, max(8, min(self.current.size) // 16), self.changed)
        self.text_alpha = self._slider(layout, "不透明", 1, 100, 100, self.changed, "%")
        self.text_angle = self._slider(layout, "旋转", -180, 180, 0, self.changed, "°")
        self.load_logo = _button("选择图片水印", self.choose_logo)
        self.clear_logo = _button("移除", self.remove_logo)
        self.clear_logo.setEnabled(False)
        layout.addLayout(_row(self.load_logo, self.clear_logo))
        self.logo_width = self._slider(layout, "水印宽", 1, 100, 18, self.changed, "%")
        self.text_anchor = QComboBox()
        self.text_anchor.addItems(["中心", "左上", "右上", "左下", "右下", "自定义"])
        self.text_anchor.currentIndexChanged.connect(self.changed)
        layout.addWidget(self.text_anchor)
        layout.addWidget(_note("单击或拖动定位。选中图片水印时以图片替代文字，移除后可继续输入。"))

    def _build_border(self, layout):
        layout.addWidget(QLabel("画框样式"))
        self.frame_color = self._color("#ffffff")
        layout.addWidget(self.frame_color)
        self.frame_px = self._slider(layout, "宽度", 0, 4096, 0, self.changed)
        self.corner = self._slider(layout, "圆角", 0, 4096, 0, self.changed)
        self.bottom_margin = QCheckBox("相纸风格，加宽底边")
        self.bottom_margin.toggled.connect(self.changed)
        layout.addWidget(self.bottom_margin)
        self.clear_frame = QCheckBox("透明留白")
        self.clear_frame.toggled.connect(self.changed)
        layout.addWidget(self.clear_frame)
        layout.addWidget(_note("边框会向外扩展画布。透明留白和圆角建议另存为 PNG。"))

    def _reset_values(self):
        self.preview_timer.stop()
        self.updating = True
        self.crop_box = None
        self._initial_crop = None
        self._resize_base = None
        self.crop_ratio.setCurrentIndex(0)
        self.ellipse.setChecked(False)
        w, h = self.current.size
        for spin, hi, val in zip(self.crop_fields, (w-1, h-1, w, h), (0, 0, w, h)):
            spin.setMaximum(hi)
            spin.setValue(val)
        self.width_px.setValue(w)
        self.height_px.setValue(h)
        self.percent.setMaximum(min(2000, max(100, 15000000 // max(w, h))))
        self._show_percent(100)
        if self.direct_resize:
            self._manual_size = None
            self.pixel_mode.setChecked(True)
        self.common_sizes.clear()
        self.common_sizes.addItem("常用尺寸 · 保持原图比例")
        for side in (100, 320, 640, 800, 1024, 1280, 1920, 2560):
            width = max(1, int(w * side / max(w, h)))
            height = max(1, int(h * side / max(w, h)))
            name = "缩略图 " if side == 100 else ""
            self.common_sizes.addItem(f"{name}{width} × {height}", (width, height))
        if self.direct_resize:
            self.common_sizes.model().item(0).setEnabled(False)
            self.common_sizes.setCurrentIndex(1)
        self.preset.setCurrentIndex(0)
        for field in self.controls.values():
            field.setValue(0)
        self.angle.setValue(0)
        self.frame_px.setValue(0)
        self.corner.setValue(0)
        self.text.clear()
        self.text_origin = None
        self.text_anchor.setCurrentIndex(0)
        self.remove_logo()
        self.view.points.clear()
        self.view.moving = None
        self.view.edge = None
        self.view.crop_start = None
        self.updating = False

    def set_mode(self, mode):
        alias = {"watermark": "text", "filter": "adjust", "frame": "border",
                 **{k: "draw" for k in BRUSHES}}
        key = alias.get(mode, mode)
        if key not in MODES:
            key = "adjust"
        if key != "crop" and self.mode == "crop" and self._initial_crop is not None:
            # Do not apply an untouched, automatically proposed crop to another tool.
            self._reset_values()
        if self.mode != key and self.mode and not self.apply():
            self.modes[key].setChecked(False)
            self.modes[self.mode].setChecked(True)
            return
        self.mode = key
        self.setWindowTitle("修改图片尺寸" if key == "resize" else "图片编辑")
        self.before_pane.setVisible(key == "resize")
        self.after_info.setVisible(key == "resize")
        if key != "resize":
            self._resize_base = None
            self.before_view.bitmap = QImage()
        for name, button in self.modes.items():
            button.setChecked(name == key)
        if not self.direct_resize:
            self.pages.setCurrentIndex(list(MODES).index(key))
        if mode in self.brushes:
            self.brushes[mode].setChecked(True)
            self.brush_changed()
        if mode == "watermark":
            self.text_anchor.setCurrentIndex(4)
            self.text_alpha.setValue(65)
        self.set_cursor()
        self.panel_tip.setText("每笔立即生效，可用 Ctrl+Z 撤销。" if key == "draw"
                               else "切换工具或完成编辑会应用当前预览。")
        if self.direct_resize:
            self.panel_tip.setText("应用尺寸仅返回看图窗口。保存会先询问，并在写入前备份原图。")
        self.preview()
        if key == "text":
            self.text.setFocus()

    def set_cursor(self):
        self.view.setCursor(Qt.CursorShape.CrossCursor if self.mode in ("crop", "draw", "text")
                            else Qt.CursorShape.OpenHandCursor)

    def pending(self):
        if self.mode == "adjust":
            return self.preset.currentIndex() > 0 or any(c.value() for c in self.controls.values())
        if self.mode == "crop":
            return self.crop_box is not None or self.ellipse.isChecked()
        if self.mode == "text":
            return bool(self.text.toPlainText().strip()) or self.text_logo is not None
        if self.mode == "resize":
            return (self.width_px.value(), self.height_px.value()) != self.current.size
        if self.mode == "rotate":
            return self.angle.value() != 0
        if self.mode == "border":
            return self.frame_px.value() > 0 or self.corner.value() > 0
        return False

    def changed(self, *_):
        if self.updating:
            return
        if self.mode in ("text", "crop", "draw"):
            if self.mode == "crop":
                self._initial_crop = None
            if self.mode == "crop" and self.ellipse.isChecked() and self.crop_box is None:
                self.set_crop((0, 0, *self.current.size))
            self.view.update()
        else:
            self.preview_timer.start()
        self.update_status()

    def update_status(self):
        if self.updating or not self.mode:
            return
        self.place_crop_bar()
        w, h = self.view.world
        suffix = ""
        if self.mode == "crop" and self.crop_box:
            x, y, r, b = self.crop_box
            suffix = f"   选区 {r - x} × {b - y}"
        elif self.mode == "resize":
            w, h = self.width_px.value(), self.height_px.value()
        self.status.setText(f"  {w} × {h} px    {self.view.scale():.0%}{suffix}")
        pending = self.pending()
        if self.direct_resize:
            parent = self.parentWidget()
            path = getattr(parent, "path", "")
            eligible = bool(path and Path(path).suffix.lower() in (".jpg", ".jpeg", ".png", ".webp", ".bmp")
                            and getattr(getattr(parent, "photo", None), "frames", 0) == 1)
            has_edits = pending or self.current is not self.original or getattr(parent, "dirty", False)
            self.save_button.setEnabled(eligible and has_edits and w * h <= MAX_PIXELS)
        self.apply_button.setEnabled(pending)
        self.discard.setEnabled(pending)
        self.undo_button.setEnabled(pending or bool(self.undo_stack))
        self.redo_button.setEnabled(not pending and bool(self.redo_stack))
        self.restore_button.setEnabled(pending or self.current is not self.original)

    def _render(self, image, preview=False):
        if self.mode == "adjust":
            return color_adjust(image, self.preset.currentText(), {k: v.value() for k, v in self.controls.items()})
        if self.mode == "crop":
            return _mask_corners(image.crop(self.crop_box or (0, 0, *image.size)), ellipse=self.ellipse.isChecked())
        if self.mode == "resize":
            size = self.width_px.value(), self.height_px.value()
            _check_size(*size)
            from images import resize_filter
            sampling = SAMPLING[self.sampling.currentText()]
            if sampling is None:
                sampling = resize_filter(self.current.size, size)
            if preview:
                factor = min(1, 1280 / max(size))
                size = tuple(max(1, round(v * factor)) for v in size)
            return image.resize(size, sampling)
        if self.mode == "rotate":
            angle = self.angle.value()
            if not preview and self.expand.isChecked():
                s, c = abs(math.sin(math.radians(angle))), abs(math.cos(math.radians(angle)))
                w, h = image.size
                _check_size(math.ceil(c*w + s*h), math.ceil(s*w + c*h))
            return image.rotate(-angle, RESAMPLE.BICUBIC, expand=self.expand.isChecked())
        if self.mode == "border":
            factor = max(image.size) / max(self.current.size)
            px = round(self.frame_px.value() * factor)
            bottom = px * (3 if self.bottom_margin.isChecked() else 1)
            _check_size(image.width + px * 2, image.height + px + bottom)
            color = (0, 0, 0, 0) if self.clear_frame.isChecked() else self.frame_color.property("color").getRgb()
            frame = ImageOps.expand(image, (px, px, px, bottom), color)
            return _mask_corners(frame, round(self.corner.value() * factor))
        if self.mode == "text":
            bitmap = _qimage(image)
            with _painter(bitmap) as p:
                self.paint_text(p)
            return _pil_image(bitmap)
        return image

    def resize_preview(self):
        """Compare the current editing step against a bounded output preview."""
        from dialogs import size_label
        from images import encode

        parent = self.parentWidget()
        path = Path(getattr(parent, "path", "") or "")
        kind = path.suffix[1:].upper() or "RGBA"
        if self._resize_base is None:
            w, h = self.current.size
            factor = min(1, 1280 / max(w, h))
            size = max(1, round(w * factor)), max(1, round(h * factor))
            self._resize_base = (self.current if size == self.current.size
                                 else self.current.resize(size, RESAMPLE.BILINEAR))
            self.before_view.set_picture(self._resize_base, (w, h))
            label = ""
            stamp = getattr(parent, "loaded_stamp", None)
            if self.current is self.original and not self.reduced and not getattr(parent, "dirty", False):
                if stamp:
                    label = f" · {size_label(stamp[1])}"
            title = "修改前"
            if path.name:
                metrics = self.before_info.fontMetrics()
                available = max(24, 196 - metrics.horizontalAdvance(title + " · " + label))
                title += " · " + metrics.elidedText(path.name, Qt.ElideMiddle, available)
                self.before_info.setToolTip(path.name)
            title += label
            self.before_info.setText(f"{title}\n{kind}   {w} × {h} px")
        w, h = self.width_px.value(), self.height_px.value()
        # Do not estimate the saved byte count by encoding a resampled proxy.
        exact = max(w, h) <= 1280 and self.current.width * self.current.height <= 8_000_000
        base = self.current if exact else self._resize_base
        rendered = self._render(base, preview=True) if self.pending() else self._resize_base
        self.view.set_picture(rendered, (w, h))
        note = "修改后"
        # Only estimate readily encoded, single stills at their exact output size.
        # Larger previews are downsampled and cannot reliably predict file size.
        ext = kind.lower()
        if exact and ext in ("jpg", "jpeg", "png", "bmp") and rendered.size == (w, h) and w*h <= 1_000_000:
            try:
                note += " · 预计 " + size_label(len(encode(rendered, ext, self.output_quality())))
            except (OSError, ValueError, MemoryError):
                pass
        if self.direct_resize and note == "修改后" and ext in ("jpg", "jpeg", "png", "bmp", "webp", "tif", "tiff"):
            note += " · 更多中可估算大小"
        self.after_info.setText(f"{note}\n{kind}   {w} × {h} px")
        self.after_info.setToolTip("预计大小按原格式另存单帧计算，实际大小取决于保存设置。")

    def preview(self):
        self.preview_timer.stop()
        if self.view.compare:
            return
        try:
            if self.mode == "resize":
                self.resize_preview()
            elif not self.pending() or self.mode in ("text", "crop", "draw"):
                self.view.set_picture(self.current)
            else:
                thumb = self.current
                if max(thumb.size) > 1280:
                    factor = 1280 / max(thumb.size)
                    shape = tuple(max(1, round(n * factor)) for n in thumb.size)
                    thumb = thumb.resize(shape, RESAMPLE.BILINEAR)
                rendered = self._render(thumb, preview=True)
                if self.mode == "adjust" or (self.mode == "rotate" and not self.expand.isChecked()):
                    size = self.current.size
                elif self.mode == "border":
                    px = self.frame_px.value()
                    size = (self.current.width + 2 * px,
                            self.current.height + (4 if self.bottom_margin.isChecked() else 2) * px)
                else:
                    factor = max(self.current.size) / max(thumb.size)
                    size = tuple(max(1, round(dim * factor)) for dim in rendered.size)
                self.view.set_picture(rendered, size)
            self.update_status()
        except (ValueError, MemoryError, OSError) as exc:
            if self.mode == "resize":
                self.after_info.setText("尺寸无效，请缩小输出尺寸。")
            self.status.setText(str(exc) or "内存不足，请减小尺寸。")

    def show_original(self, state):
        self.view.compare = state
        self.place_crop_bar()
        if state:
            self.view.set_picture(self.original)
        else:
            self.preview()

    def reset_draft(self):
        self._reset_values()
        self.preview()

    def _commit(self, image):
        self.redo_stack.clear()
        self.undo_stack.append(self.current)
        total = 0
        for index, step in enumerate(reversed(self.undo_stack)):
            total += step.width * step.height * 4
            if index >= 20 or (index > 0 and total > HISTORY_BYTES):
                del self.undo_stack[:-index]
                break
        self._set_image(image)

    def _set_image(self, image):
        if self.current.size != image.size:
            self.view.zoom_to()
        self.current = image
        self.reset_draft()

    def apply(self):
        if not self.pending():
            return True
        try:
            self._commit(self._render(self.current))
            return True
        except (MemoryError, ValueError, OSError, OverflowError) as exc:
            QMessageBox.warning(self, "无法应用编辑", str(exc) or "内存不足，请减小图片尺寸。")
            return False

    def accept(self):
        if self.apply():
            if self.current is not self.original:
                self.result_image = self.current
            super().accept()

    def undo(self):
        if self.pending():
            self.reset_draft()
        elif self.undo_stack:
            self.redo_stack.append(self.current)
            self._set_image(self.undo_stack.pop())

    def redo(self):
        if self.redo_stack and not self.pending():
            self.undo_stack.append(self.current)
            self._set_image(self.redo_stack.pop())

    def restore(self):
        if self.current is self.original:
            self.reset_draft()
        else:
            self._commit(self.original)

    def transpose(self, trans):
        if self.apply():
            self._commit(self.current.transpose(trans))

    def sync_size(self, width_first):
        if self.updating:
            return
        if self.lock.isChecked():
            w, h = self.current.size
            if width_first:
                with QSignalBlocker(self.height_px):
                    self.height_px.setValue(max(1, round(self.width_px.value() * h / w)))
            else:
                with QSignalBlocker(self.width_px):
                    self.width_px.setValue(max(1, round(self.height_px.value() * w / h)))
        value = (self.width_px.value() / self.current.width if width_first
                 else self.height_px.value() / self.current.height)
        self._show_percent(round(value * 100))
        self.changed()

    def _show_percent(self, pct):
        with QSignalBlocker(self.percent), QSignalBlocker(self.percent_slider):
            self.percent.setValue(pct)
            self.percent_slider.setMaximum(min(self.percent.maximum(), max(200, self.percent.value())))
            self.percent_slider.setValue(self.percent.value())

    def scale_size(self, pct):
        if self.updating:
            return
        self._show_percent(pct)
        pct = self.percent.value()
        with QSignalBlocker(self.width_px), QSignalBlocker(self.height_px):
            self.width_px.setValue(max(1, round(self.current.width * pct / 100)))
            self.height_px.setValue(max(1, round(self.current.height * pct / 100)))
        self.changed()

    def choose_size(self, index):
        if self.updating or index <= 0:
            return
        w, h = self.common_sizes.itemData(index)
        with QSignalBlocker(self.width_px), QSignalBlocker(self.height_px):
            self.width_px.setValue(w)
            self.height_px.setValue(h)
        self._show_percent(round(100 * max(w, h) / max(self.current.size)))
        if not self.direct_resize:
            self.common_sizes.setCurrentIndex(0)
        self.changed()

    def ratio(self):
        ratio = RATIOS[self.crop_ratio.currentText()]
        return ratio if ratio is not None else self.current.width / self.current.height

    def center_crop(self, *_):
        if self.updating:
            return
        w, h = self.current.size
        ratio = self.ratio() or w / h
        width, height = max(1, round(min(w, h * ratio))), max(1, round(min(h, w / ratio)))
        x, y = (w - width) // 2, (h - height) // 2
        self.set_crop((x, y, x + width, y + height))

    def edit_crop(self, index):
        if self.updating:
            return
        w, h = self.current.size
        x, y, width, height = [field.value() for field in self.crop_fields]
        ratio = self.ratio()
        if ratio:
            if index == 3:
                width = max(1, min(w, round(height * ratio)))
            else:
                width = max(1, min(width, round(h * ratio)))
            height = max(1, min(h, round(width / ratio)))
        x, y = min(w - width, x), min(h - height, y)
        self.set_crop((x, y, x + width, y + height))

    def set_crop(self, box):
        self.crop_box = box
        x, y, r, b = box
        for field, v in zip(self.crop_fields, (x, y, r - x, b - y)):
            with QSignalBlocker(field):
                field.setValue(v)
        self.changed()

    @property
    def brush(self):
        return next(name for name, btn in self.brushes.items() if btn.isChecked())

    def brush_changed(self):
        special = self.brush in ("mosaic", "blur")
        self.ink.setEnabled(not special and self.brush != "eraser")
        self.fill.setEnabled(self.brush in ("rect", "ellipse"))
        self.opacity.setEnabled(not special)
        if special:
            self.brush_tip.setText("拖动选取要遮挡的矩形区域，粗细控制处理强度。")
        elif self.brush == "eraser":
            self.brush_tip.setText("拖动画笔将图像擦为透明，建议另存为 PNG。")
        else:
            self.brush_tip.setText("在图片上拖动画笔。粗细按当前画布像素计算。")

    def draw_live(self, painter, points):
        _draw_stroke(painter, self.brush, points, self.thickness.value(), self.ink.property("color"),
                     self.fill.isChecked(), self.opacity.value() / 100)

    def draw_finish(self, points):
        try:
            if self.brush in ("mosaic", "blur"):
                box = _inside_box(points[0], points[-1], self.current.size)
                part = self.current.crop(box)
                block = max(2, self.thickness.value())
                if self.brush == "mosaic":
                    size = max(1, part.width // block), max(1, part.height // block)
                    patch = part.resize(size, RESAMPLE.BOX).resize(part.size, RESAMPLE.NEAREST)
                else:
                    patch = part.filter(ImageFilter.GaussianBlur(block))
                result = self.current.copy()
                result.paste(patch, box)
            else:
                canvas = _qimage(self.current)
                with _painter(canvas) as p:
                    self.draw_live(p, points)
                result = _pil_image(canvas)
            self._commit(result)
        except (ValueError, MemoryError, OSError) as exc:
            QMessageBox.warning(self, "无法应用标注", str(exc) or "内存不足，请缩小图片。")

    def choose_logo(self):
        path, _ = QFileDialog.getOpenFileName(self, "选择图片水印", "",
                                              "图片 (*.png *.jpg *.jpeg *.webp *.bmp *.gif *.tif *.tiff)")
        if not path:
            return
        try:
            with Image.open(path) as logo:
                logo = ImageOps.exif_transpose(logo)
                logo.thumbnail((4096, 4096))
                self.text_logo = _qimage(logo)
        except (OSError, ValueError, MemoryError, Image.DecompressionBombError) as exc:
            QMessageBox.warning(self, "无法打开水印", str(exc) or "图片过大")
            return
        self.clear_logo.setEnabled(True)
        self.text.setEnabled(False)
        self.changed()

    def remove_logo(self):
        self.text_logo = None
        self.clear_logo.setEnabled(False)
        self.text.setEnabled(True)
        self.changed()

    def position_text(self, pos):
        self.text_origin = QPointF(_limit(pos.x(), 0, self.current.width),
                                   _limit(pos.y(), 0, self.current.height))
        self.text_anchor.setCurrentIndex(5)
        self.view.update()

    def paint_text(self, painter):
        if not self.pending():
            return
        painter.save()
        painter.setOpacity(self.text_alpha.value() / 100)
        w, h = self.current.size
        logo = self.text_logo
        if logo is None:
            font = self.font_box.currentFont()
            font.setPixelSize(self.font_px.value())
            font.setBold(self.bold.isChecked())
            painter.setFont(font)
            metrics = QFontMetricsF(font)
            lines = self.text.toPlainText().split("\n")
            width = max(metrics.horizontalAdvance(line) for line in lines)
            height = len(lines) * metrics.lineSpacing()
        else:
            width = w * self.logo_width.value() / 100
            height = width * logo.height() / logo.width()
        angle = self.text_angle.value()
        c, s = abs(math.cos(math.radians(angle))), abs(math.sin(math.radians(angle)))
        bw, bh = width * c + height * s, height * c + width * s
        margin = min(w, h) * 0.03
        left, top = min(w / 2, margin + bw / 2), min(h / 2, margin + bh / 2)
        center = QPointF(w / 2, h / 2)
        locations = [center, QPointF(left, top), QPointF(w - left, top),
                     QPointF(left, h - top), QPointF(w - left, h - top),
                     self.text_origin if self.text_origin is not None else center]
        origin = locations[self.text_anchor.currentIndex()]
        if self.tile_text.isChecked():
            dx, dy = max(bw * 1.6, w / 20, 1), max(bh * 2.0, h / 20, 1)
            positions = (QPointF(origin.x() % dx + i * dx, origin.y() % dy + j * dy)
                         for j in range(-1, math.ceil(h / dy) + 1)
                         for i in range(-1, math.ceil(w / dx) + 1))
        else:
            positions = (origin,)
        for pt in positions:
            painter.save()
            painter.translate(pt)
            painter.rotate(angle)
            painter.translate(-width / 2, -height / 2)
            if logo is not None:
                painter.drawImage(QRectF(0, 0, width, height), logo)
            else:
                for n, line in enumerate(lines):
                    base = QPointF(0, metrics.ascent() + n * metrics.lineSpacing())
                    if self.shadow.isChecked():
                        shift = max(1, self.font_px.value() / 20)
                        painter.setPen(QColor(0, 0, 0, 175))
                        painter.drawText(base + QPointF(shift, shift), line)
                    painter.setPen(self.text_color.property("color"))
                    painter.drawText(base, line)
            painter.restore()
        painter.restore()

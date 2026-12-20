"""Local template and layered poster designer for 千千看图."""
from __future__ import annotations

import contextlib
from dataclasses import replace
from pathlib import Path
from uuid import uuid4

from PySide6.QtCore import Qt, QPointF, QRectF, QSize, QTimer
from PySide6.QtGui import (
    QColor, QFont, QIcon, QPainter, QPen, QPixmap, QShortcut, QTransform,
)
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QColorDialog, QComboBox, QDialog, QFileDialog, QFontComboBox,
    QFrame, QGridLayout, QHBoxLayout, QLabel, QListWidget, QListWidgetItem, QMessageBox,
    QPlainTextEdit, QPushButton, QScrollArea, QSpinBox, QVBoxLayout, QWidget,
)

import images
from design_model import (
    KINDS, PROJECT, PROJECT_TYPES, MAX_LAYERS, MAX_ASSETS, MAX_PIXELS, Layer, templates, draw_project,
    output_size, render, save_project, load_project, export,
)


def _btn(label, slot, primary=False):
    button = QPushButton(label)
    button.setAutoDefault(False)
    button.clicked.connect(lambda: slot())
    button.setCursor(Qt.CursorShape.PointingHandCursor)
    if primary:
        button.setObjectName("primary")
    return button


def _spin(low, high):
    field = QSpinBox()
    field.setRange(low, high)
    field.setKeyboardTracking(False)
    return field


def _row(*widgets):
    row = QHBoxLayout()
    row.setSpacing(5)
    for w in widgets:
        if w is None:
            row.addStretch()
        elif isinstance(w, str):
            row.addWidget(QLabel(w))
        else:
            row.addWidget(w)
    return row


def _title(text):
    label = QLabel(text)
    label.setStyleSheet("font-weight:600; color:#98cfbf; padding:3px 0;")
    return label


def _limit(v, a, b):
    return max(a, min(b, v))


def _transform(layer):
    t = QTransform()
    t.translate(layer.x+layer.w/2, layer.y+layer.h/2)
    t.rotate(layer.angle)
    t.translate(-layer.w/2, -layer.h/2)
    return t


class Artboard(QWidget):
    def __init__(self, editor):
        super().__init__()
        self.editor = editor
        self.setMinimumSize(180, 210)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setMouseTracking(True)
        self.setAcceptDrops(True)
        self.gesture = None
        self.guide = [False, False]

    def area(self):
        d = self.editor.document
        f = min((self.width()-50)/d.width, (self.height()-50)/d.height)
        w, h = d.width*f, d.height*f
        return QRectF((self.width()-w)/2, (self.height()-h)/2, w, h)

    def to_doc(self, point):
        box = self.area()
        return (point - box.topLeft()) * (self.editor.document.width / box.width())

    def paintEvent(self, event):
        p = QPainter(self)
        try:
            box = self.area()
            p.fillRect(self.rect(), QColor("#0f1319"))
            p.fillRect(box.translated(3, 5), QColor("#080b10"))
            d = self.editor.document
            draw_project(p, d, self.editor.assets, box)
            layer = self.editor.active()
            if not layer or not layer.visible:
                return
            f = box.width()/d.width
            p.translate(box.topLeft())
            p.scale(f, f)
            p.setPen(QPen(QColor("#62e4c2"), 1.5/f))
            if self.guide[0]:
                p.drawLine(QPointF(d.width/2, 0), QPointF(d.width/2, d.height))
            if self.guide[1]:
                p.drawLine(QPointF(0, d.height/2), QPointF(d.width, d.height/2))
            p.setTransform(_transform(layer), True)
            p.drawRect(QRectF(0, 0, layer.w, layer.h))
            if not layer.locked:
                p.setBrush(QColor("#ffffff"))
                p.drawRect(QRectF(layer.w-5/f, layer.h-5/f, 10/f, 10/f))
        finally:
            p.end()

    def hit(self, pos):
        point = self.to_doc(pos)
        d = self.editor.document
        for index in reversed(range(len(d.layers))):
            a = d.layers[index]
            if not a.visible or a.locked:
                continue
            relative = _transform(a).inverted()[0].map(point)
            if QRectF(0, 0, a.w, a.h).contains(relative):
                return index
        return -1

    def on_corner(self, pos):
        a = self.editor.active()
        if not a or a.locked or not a.visible:
            return False
        point = self.to_doc(pos)
        handle = _transform(a).map(QPointF(a.w, a.h))
        return (handle-point).manhattanLength() * self.area().width() / self.editor.document.width < 16

    def mousePressEvent(self, e):
        if e.button() != Qt.MouseButton.LeftButton:
            return
        self.setFocus()
        ed = self.editor
        resize = self.on_corner(e.position())
        if not resize:
            ed.select(self.hit(e.position()))
        if ed.active() and not ed.active().locked:
            self.gesture = (self.to_doc(e.position()), ed.document.clone(), ed.index, resize)

    def mouseMoveEvent(self, e):
        if self.gesture is None:
            shape = (Qt.CursorShape.SizeFDiagCursor if self.on_corner(e.position()) else
                     Qt.CursorShape.SizeAllCursor if self.hit(e.position()) >= 0 else Qt.CursorShape.ArrowCursor)
            self.setCursor(shape)
            return
        origin, before, index, resize = self.gesture
        ed = self.editor
        if ed.index != index or not ed.active():
            self.gesture = None
            return
        src = before.layers[index]
        layer = ed.active()
        delta = self.to_doc(e.position()) - origin
        if delta.manhattanLength() * self.area().width() / before.width < 1 and layer == src:
            return
        if resize:
            inverted = _transform(src).inverted()[0]
            point = QPointF(src.w, src.h) + (inverted.map(self.to_doc(e.position())) - inverted.map(origin))
            layer.w, layer.h = _limit(round(point.x()), 2, 32000), _limit(round(point.y()), 2, 32000)
            if e.modifiers() & Qt.KeyboardModifier.ShiftModifier:
                factor = min(layer.w/src.w, layer.h/src.h)
                layer.w, layer.h = max(1,round(src.w*factor)), max(1,round(src.h*factor))
            top = _transform(src).map(QPointF())
            adjust = top - _transform(layer).map(QPointF())
            layer.x = _limit(round(layer.x+adjust.x()), -32000, 32000)
            layer.y = _limit(round(layer.y+adjust.y()), -32000, 32000)
        else:
            for i, (attr, length, limit) in enumerate((("x", src.w, before.width), ("y", src.h, before.height))):
                raw = getattr(src, attr) + (delta.x() if i == 0 else delta.y())
                center = (limit - length) / 2
                self.guide[i] = (abs(raw-center)*self.area().width()/before.width < 5 and
                                 not e.modifiers() & Qt.KeyboardModifier.AltModifier)
                setattr(layer, attr, _limit(round(center if self.guide[i] else raw), -32000, 32000))
        ed.update_numbers()
        self.update()

    def mouseReleaseEvent(self, e):
        if self.gesture:
            self.mouseMoveEvent(e)
        if self.gesture:
            _, previous, idx, _ = self.gesture
            if previous != self.editor.document:
                self.editor.remember(previous, idx)
            self.gesture = None
            self.guide = [False, False]
            self.update()

    def mouseDoubleClickEvent(self, e):
        self.gesture = None
        a = self.editor.active()
        if a and not a.locked:
            if a.kind == "text":
                self.editor.text.setFocus()
                self.editor.text.selectAll()
            elif a.kind == "image":
                self.editor.pick_image(True)
            else:
                self.editor.pick_color()

    def keyPressEvent(self, e):
        keys = {Qt.Key.Key_Left: (-1, 0), Qt.Key.Key_Right: (1, 0),
                Qt.Key.Key_Down: (0, 1), Qt.Key.Key_Up: (0, -1)}
        if e.key() == Qt.Key.Key_Delete:
            self.editor.delete()
        elif e.key() in keys:
            x, y = keys[e.key()]
            step = 10 if e.modifiers() & Qt.KeyboardModifier.ShiftModifier else 1
            self.editor.nudge(x*step, y*step)
        else:
            super().keyPressEvent(e)

    def dragEnterEvent(self, event):
        if any(u.isLocalFile() for u in event.mimeData().urls()):
            event.acceptProposedAction()

    def dropEvent(self, event):
        files = [u.toLocalFile() for u in event.mimeData().urls() if u.isLocalFile()]
        if files:
            if images.suffix(files[0]) in PROJECT_TYPES:
                self.editor.open_file(files[0])
            else:
                hit = self.hit(event.position())
                self.editor.select(hit)
                replace_current = bool(self.editor.active() and self.editor.active().kind == "image")
                self.editor.insert_files(files, replace_current)
            event.acceptProposedAction()


class DesignDialog(QDialog):
    """Use result_image only after acceptance. Direct exports never change the viewer."""
    def __init__(self, image=None, parent=None, project=None):
        super().__init__(parent)
        self.setWindowFlag(Qt.WindowType.WindowMaximizeButtonHint, True)
        bounds = self.screen().availableGeometry()
        self.resize(min(1370, int(bounds.width()*.94)), min(865, int(bounds.height()*.93)))
        self.setMinimumSize(868, 535)
        self.setObjectName("designer")
        self.setStyleSheet("""
          QDialog#designer {background:#15191f;}
          QDialog#designer QFrame#panel {background:#1c232c; border-radius:7px;}
          QDialog#designer QPushButton {padding:6px 8px;}
          QDialog#designer QPushButton#primary {padding:7px 14px;}
          QDialog#designer QListWidget {background:#10151b; border:none; padding:3px; outline:0;}
          QDialog#designer QListWidget::item {padding:4px; border-radius:4px;}
          QDialog#designer QListWidget::item:selected {background:#255146; color:#d9fff1;}
          QDialog#designer QListWidget::item:hover {background:#30414b;}
          QDialog#designer QSpinBox {padding:3px;}
          QDialog#designer QScrollArea {background:transparent; border:none;}
          QDialog#designer QPlainTextEdit {background:#10151b; border:1px solid #3c4651; border-radius:5px;}
        """)
        self.result_image = None
        self.history = []
        self.future = []
        self.assets = {}
        self.stock = templates()
        self.document = self.stock[0].clone()
        self.seed = ""
        if image is not None and not project:
            self.seed = self.add_asset(image)
            self.document.layers[2].asset = self.seed
        if project:
            self.document, self.assets = load_project(project)
            self.seed = ""
        self.index = -1
        self.saved = self.document.clone()
        self.filepath = Path(project) if project else None
        self.busy = True
        self.coalesce = QTimer(self, singleShot=True, interval=750)
        self.coalesce.timeout.connect(self._clear_coalesce)
        self.last_key = None
        self.setup_ui()
        self.busy = False
        self.refresh()
        for key, slot in (("Ctrl+S", self.save), ("Ctrl+O", self.open_file), ("Ctrl+Shift+S", self.save_as),
                          ("Ctrl+Z", self.undo), ("Ctrl+Y", self.redo), ("Ctrl+D", self.duplicate),
                          ("Ctrl+E", self.export_image)):
            QShortcut(key, self).activated.connect(slot)

    def _clear_coalesce(self):
        self.last_key = None

    def setup_ui(self):
        root = QVBoxLayout(self)
        top = _row(_btn("打开工程", self.open_file), _btn("保存", self.save), _btn("另存工程", self.save_as))
        self.undo_btn = _btn("撤销", self.undo)
        self.redo_btn = _btn("重做", self.redo)
        top.addSpacing(8)
        top.addWidget(self.undo_btn)
        top.addWidget(self.redo_btn)
        top.addStretch()
        top.addWidget(_btn("＋ 文字", lambda: self.add("text")))
        top.addWidget(_btn("＋ 图片", self.pick_image))
        self.shape = QComboBox()
        self.shape.addItem("＋ 图形")
        for key, text in KINDS.items():
            if key not in ("text", "image"):
                self.shape.addItem(text, key)
        self.shape.activated.connect(self.shape_selected)
        top.addWidget(self.shape)
        top.addWidget(_btn("带回看图", self.accept, True))
        root.addLayout(top)

        mid = QHBoxLayout()
        root.addLayout(mid, 1)
        left = QFrame()
        left.setObjectName("panel")
        left.setFixedWidth(206)
        lc = QVBoxLayout(left)
        lc.setContentsMargins(9, 11, 9, 10)
        lc.addWidget(_title("模板"))
        self.gallery = QListWidget()
        self.gallery.setIconSize(QSize(76, 78))
        self.gallery.setSpacing(2)
        for d in self.stock:
            item = QListWidgetItem(QIcon(QPixmap.fromImage(render(d, {}, thumbnail=152))),
                                   f"{d.title}\n{d.width}×{d.height}")
            item.setSizeHint(QSize(162, 86))
            self.gallery.addItem(item)
        self.gallery.itemClicked.connect(lambda it: self.set_template(self.gallery.row(it)))
        self.gallery.itemActivated.connect(lambda it: self.set_template(self.gallery.row(it)))
        lc.addWidget(self.gallery, 1)
        lc.addWidget(_title("画布尺寸  ·  px"))
        self.dw, self.dh = _spin(16, 16000), _spin(16, 16000)
        lc.addLayout(_row(self.dw, "×", self.dh))
        lc.addLayout(_row(_btn("调整尺寸", self.resize_document), _btn("背景色", lambda: self.pick_color(True))))
        mid.addWidget(left)
        self.board = Artboard(self)
        mid.addWidget(self.board, 1)

        right = QFrame()
        right.setObjectName("panel")
        right.setFixedWidth(290)
        rc = QVBoxLayout(right)
        rc.addWidget(_title("图层"))
        self.stack = QListWidget()
        self.stack.setMinimumHeight(98)
        self.stack.setMaximumHeight(210)
        self.stack.currentRowChanged.connect(self.row_changed)
        rc.addWidget(self.stack, 1)
        rc.addLayout(_row(_btn("上移", lambda: self.shift(1)), _btn("下移", lambda: self.shift(-1)),
                          _btn("复制", self.duplicate), _btn("删除", self.delete)))
        self.visible_layer, self.lock = QCheckBox("显示"), QCheckBox("锁定")
        self.visible_layer.toggled.connect(lambda v: self.change("visible", v))
        self.lock.toggled.connect(lambda v: self.change("locked", v))
        self.describe = _title("属性")
        rc.addLayout(_row(self.describe, None, self.visible_layer, self.lock))
        self.inspector = QWidget()
        self.inspector.setStyleSheet("QWidget#props {background:#1c232c;}")
        self.inspector.setObjectName("props")
        fields = QVBoxLayout(self.inspector)
        fields.setContentsMargins(0, 2, 4, 0)
        fields.setSpacing(9)
        self.numbers = {}
        geo = QGridLayout()
        for i, (caption, attr, lo, hi) in enumerate((
                ("X", "x", -32000, 32000), ("Y", "y", -32000, 32000),
                ("宽", "w", 1, 32000), ("高", "h", 1, 32000),
                ("旋转", "angle", -180, 180), ("不透明", "opacity", 0, 100))):
            spin = _spin(lo, hi)
            spin.setMinimumWidth(72)
            if attr in ("angle", "opacity"):
                spin.setSuffix("°" if attr == "angle" else "%")
            spin.valueChanged.connect(lambda value, key=attr: self.change(key, value))
            geo.addWidget(QLabel(caption), i//2, i%2*2)
            geo.addWidget(spin, i//2, i%2*2+1)
            self.numbers[attr] = spin
        fields.addLayout(geo)
        fields.addLayout(_row(_btn("水平居中", lambda: self.center(True)), _btn("垂直居中", lambda: self.center(False))))
        self.color_btn = _btn("颜色", self.pick_color)
        fields.addWidget(self.color_btn)

        self.text_panel = QWidget()
        text_box = QVBoxLayout(self.text_panel)
        text_box.setContentsMargins(0, 0, 0, 0)
        self.text = QPlainTextEdit()
        self.text.setFixedHeight(80)
        self.text.textChanged.connect(self.text_changed)
        text_box.addWidget(self.text)
        self.font_box = QFontComboBox()
        self.font_box.currentFontChanged.connect(lambda f: self.change("font", f.family()))
        text_box.addWidget(self.font_box)
        self.size_px = _spin(1, 2000)
        self.size_px.valueChanged.connect(lambda v: self.change("size", v))
        self.bold = QCheckBox("加粗")
        self.bold.toggled.connect(lambda v: self.change("bold", v))
        self.alignment = QComboBox()
        self.alignment.addItems(["靠左", "居中", "靠右"])
        self.alignment.currentIndexChanged.connect(lambda i: self.change("align", i))
        text_box.addLayout(_row("字号", self.size_px, self.bold, self.alignment))
        fields.addWidget(self.text_panel)
        self.photo_panel = QWidget()
        image_box = QVBoxLayout(self.photo_panel)
        image_box.setContentsMargins(0, 0, 0, 0)
        image_box.addWidget(_btn("替换图片…", lambda: self.pick_image(True)))
        self.fit = QComboBox()
        self.fit.addItems(["填满裁切", "完整显示", "拉伸适配"])
        self.fit.currentIndexChanged.connect(lambda i: self.change("fit", i))
        image_box.addWidget(self.fit)
        for caption, attr, low, high in (("图片缩放 %", "zoom", 100, 400),
                                         ("水平取景", "shift_x", -100, 100), ("垂直取景", "shift_y", -100, 100)):
            spin = _spin(low, high)
            spin.valueChanged.connect(lambda v, k=attr: self.change(k, v))
            image_box.addLayout(_row(caption, spin))
            self.numbers[attr] = spin
        fields.addWidget(self.photo_panel)
        self.radius = _spin(0, 16000)
        self.radius.valueChanged.connect(lambda r: self.change("radius", r))
        self.radius_label = QLabel("圆角半径")
        fields.addLayout(_row(self.radius_label, self.radius))
        fields.addStretch()
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setWidget(self.inspector)
        rc.addWidget(self.scroll, 3)
        mid.addWidget(right)
        self.notice = QLabel()
        self.notice.setStyleSheet("color:#a3b4c2;")
        self.notice.setMinimumWidth(160)
        self.multiplier = QComboBox()
        self.multiplier.addItems(["原尺寸", "2 倍", "3 倍", "4 倍"])
        self.multiplier.currentIndexChanged.connect(self.update_status)
        self.dimensions = QLabel()
        root.addLayout(_row(self.notice, None, self.dimensions, self.multiplier,
                            _btn("导出图片", self.export_image, True), _btn("关闭", self.reject)))

    def active(self):
        layers = self.document.layers
        return layers[self.index] if 0 <= self.index < len(layers) else None

    def update_numbers(self):
        a = self.active()
        if a:
            self.busy = True
            for k, spin in self.numbers.items():
                spin.setValue(getattr(a, k))
            self.busy = False

    def update_status(self, *_):
        if self.busy:
            return
        mark = " *" if self.document != self.saved else ""
        title = self.filepath.stem if self.filepath else self.document.title
        self.setWindowTitle(f"{title}{mark}   ·   图片设计")
        self.undo_btn.setEnabled(bool(self.history))
        self.redo_btn.setEnabled(bool(self.future))
        factor = self.multiplier.currentIndex()+1
        d = self.document
        self.dimensions.setText(f"{d.width*factor} × {d.height*factor} px")
        self.notice.setText("拖动排版，右下角缩放，双击改文字或换图。")

    def row_changed(self, row):
        if not self.busy:
            self.select(len(self.document.layers)-row-1 if row >= 0 else -1)

    def select(self, index):
        self.last_key = None
        self.index = index
        a = self.active()
        self.busy = True
        self.stack.setCurrentRow(len(self.document.layers)-index-1 if a else -1)
        self.inspector.setEnabled(bool(a and not a.locked))
        self.visible_layer.setEnabled(bool(a))
        self.lock.setEnabled(bool(a))
        self.visible_layer.setChecked(bool(a and a.visible))
        self.lock.setChecked(bool(a and a.locked))
        self.describe.setText(KINDS[a.kind] if a else "未选图层")
        self.text_panel.setVisible(bool(a and a.kind == "text"))
        self.photo_panel.setVisible(bool(a and a.kind == "image"))
        self.color_btn.setVisible(bool(a and a.kind != "image"))
        self.radius.setVisible(bool(a and a.kind in ("rect", "image")))
        self.radius_label.setVisible(not self.radius.isHidden())
        if a:
            self.color_btn.setText("颜色   " + a.color.upper())
            fg = "#142127" if QColor(a.color).lightness() > 158 else "white"
            self.color_btn.setStyleSheet(f"background:{a.color}; color:{fg};border:1px solid #72818a;")
            self.radius.setValue(a.radius)
            self.text.setPlainText(a.text)
            self.font_box.setCurrentFont(QFont(a.font))
            self.size_px.setValue(a.size)
            self.bold.setChecked(a.bold)
            self.alignment.setCurrentIndex(a.align)
            self.fit.setCurrentIndex(a.fit)
        self.busy = False
        self.update_numbers()
        self.scroll.verticalScrollBar().setValue(0)
        self.board.update()
        self.update_status()

    def refresh(self):
        self.busy = True
        self.dw.setValue(self.document.width)
        self.dh.setValue(self.document.height)
        self.stack.clear()
        for a in reversed(self.document.layers):
            self.stack.addItem(self.layer_label(a))
        self.busy = False
        self.select(self.index)

    @staticmethod
    def layer_label(a):
        badge = "隐藏  " if not a.visible else "锁定  " if a.locked else ""
        return badge + a.title

    def remember(self, document, index, key=None):
        if key is None or key != self.last_key:
            self.history.append((document, index))
            self.history = self.history[-35:]
        self.future.clear()
        self.last_key = key
        self.coalesce.start()
        self.prune()
        self.update_status()

    def prune(self):
        keys = {self.seed} | self.document.assets()
        for d, _ in self.history + self.future:
            keys.update(d.assets())
        for key in list(self.assets):
            if key not in keys:
                del self.assets[key]

    def _travel(self, source, target):
        if source and not self.board.gesture:
            target.append((self.document.clone(), self.index))
            self.document, self.index = source.pop()
            self.refresh()

    def undo(self):
        self._travel(self.history, self.future)

    def redo(self):
        self._travel(self.future, self.history)

    def change(self, key, value):
        if self.busy:
            return
        a = self.active()
        if not a or (a.locked and key not in ("visible", "locked")) or getattr(a, key) == value:
            return
        old = self.document.clone()
        setattr(a, key, value)
        self.remember(old, self.index, (self.index, key))
        self.stack.item(len(self.document.layers)-1-self.index).setText(self.layer_label(a))
        if key in ("color", "locked"):
            self.select(self.index)
        self.board.update()

    def text_changed(self):
        if self.busy:
            return
        value = self.text.toPlainText()
        if len(value) > 4000:
            self.busy = True
            self.text.setPlainText(value[:4000])
            self.busy = False
            QMessageBox.information(self, "文字长度", "单个文字图层最多容纳 4000 字。")
        self.change("text", value[:4000])

    def center(self, horizontal):
        a = self.active()
        if a:
            if horizontal:
                self.change("x", (self.document.width-a.w)//2)
            else:
                self.change("y", (self.document.height-a.h)//2)
            self.update_numbers()

    def nudge(self, dx, dy):
        a = self.active()
        if a:
            if dx:
                self.change("x", _limit(a.x+dx, -32000, 32000))
            if dy:
                self.change("y", _limit(a.y+dy, -32000, 32000))
            self.update_numbers()

    def pick_color(self, background=False):
        a = self.active()
        if not background and (not a or a.locked):
            return
        old = self.document.background if background else a.color
        color = QColorDialog.getColor(QColor(old), self, "选择背景色" if background else "选择颜色")
        if not color.isValid() or color.name() == old:
            return
        if background:
            before = self.document.clone()
            self.document.background = color.name()
            self.remember(before, self.index)
            self.board.update()
        else:
            self.change("color", color.name())

    def set_template(self, index):
        new = self.stock[index].clone()
        for layer in new.layers:
            if layer.kind == "image":
                layer.asset = self.seed
                break
        if self.document == new:
            return
        before, idx = self.document, self.index
        self.document, self.index = new, -1
        self.remember(before, idx)
        self.refresh()

    def resize_document(self):
        d = self.document
        w, h = self.dw.value(), self.dh.value()
        if (w, h) == (d.width, d.height):
            return
        try:
            output_size(replace(d, width=w, height=h))
        except ValueError as e:
            QMessageBox.warning(self, "尺寸无效", str(e))
            self.refresh()
            return
        before = d.clone()
        sx, sy = w/d.width, h/d.height
        for layer in d.layers:
            for attr, ratio, lo, hi in (("x",sx,-32000,32000), ("y",sy,-32000,32000),
                                        ("w",sx,1,32000), ("h",sy,1,32000),
                                        ("size",min(sx,sy),1,2000), ("radius",min(sx,sy),0,16000)):
                setattr(layer, attr, _limit(round(getattr(layer, attr)*ratio), lo, hi))
        d.width, d.height = w, h
        self.remember(before, self.index)
        self.refresh()

    def shape_selected(self, index):
        if index:
            key = self.shape.itemData(index)
            self.shape.setCurrentIndex(0)
            self.add(key)

    def insert(self, layer):
        if len(self.document.layers) >= MAX_LAYERS:
            QMessageBox.warning(self, "图层上限", f"一个工程最多 {MAX_LAYERS} 个图层。")
            return
        before, idx = self.document.clone(), self.index
        self.document.layers.append(layer)
        self.index = len(self.document.layers)-1
        self.remember(before, idx)
        self.refresh()

    def add(self, kind, asset=""):
        w, h = self.document.width, self.document.height
        s = max(8, min(w, h) // 3)
        if kind == "text":
            a = Layer("text", w//8, h//2 - s//3, w*3//4, 2*s//3, "#252728", "输入文字",
                      size=max(4, s//4), bold=True, align=1)
        elif kind == "image":
            picture = self.assets[asset]
            factor = min(w*.7/picture.width(), h*.7/picture.height())
            iw, ih = max(1,round(factor*picture.width())), max(1,round(factor*picture.height()))
            a = Layer("image", (w-iw)//2, (h-ih)//2, iw, ih, asset=asset)
        else:
            a = Layer(kind, (w-s)//2, (h-s)//2, s, s, "#e88454")
        self.insert(a)
        if kind == "text":
            self.text.setFocus()
            self.text.selectAll()

    def duplicate(self):
        a = self.active()
        if a:
            self.insert(replace(a, locked=False, visible=True, x=min(32000,a.x+20), y=min(32000,a.y+20)))

    def delete(self):
        if not self.active() or self.active().locked:
            return
        before, idx = self.document.clone(), self.index
        self.document.layers.pop(idx)
        self.index = min(len(self.document.layers)-1, idx)
        self.remember(before, idx)
        self.refresh()

    def shift(self, delta):
        target = self.index+delta
        layers = self.document.layers
        if self.active() and not self.active().locked and 0 <= target < len(layers):
            before, idx = self.document.clone(), self.index
            layers.insert(target, layers.pop(idx))
            self.index = target
            self.remember(before, idx)
            self.refresh()

    def add_asset(self, image):
        if image.width*image.height > MAX_PIXELS or max(image.size) > 64000:
            raise ValueError("单张图片请控制在 6400 万像素和 64000 像素边长以内。")
        key = uuid4().hex
        self.assets[key] = images.qimage(image)
        return key

    def pick_image(self, replace_current=False):
        if replace_current:
            name, _ = QFileDialog.getOpenFileName(self, "替换图片", "", images.FILTER)
            files = [name] if name else []
        else:
            files, _ = QFileDialog.getOpenFileNames(self, "添加本地素材", "", images.FILTER)
        self.insert_files(files, replace_current)

    def insert_files(self, files, replace_current):
        for path in files:
            try:
                a = self.active()
                swap = replace_current and a and a.kind == "image" and not a.locked
                if not swap and len(self.document.layers) >= MAX_LAYERS:
                    raise ValueError("图层数量达到上限。")
                with contextlib.closing(images.Photo(path)) as photo:
                    working = self.document.clone()
                    if swap:
                        working.layers[self.index].asset = ""
                    total = sum(self.assets[k].width()*self.assets[k].height() for k in working.assets())
                    if total + photo.image.width*photo.image.height > MAX_ASSETS:
                        raise ValueError("工程素材合计最多 7200 万像素。请缩小图片后再添加。")
                    key = self.add_asset(photo.image)
                if swap:
                    self.change("asset", key)
                else:
                    self.add("image", key)
                replace_current = False
                while self.history and sum(pic.width()*pic.height() for pic in self.assets.values()) > 112_000_000:
                    self.history.pop(0)
                    self.prune()
            except Exception as exc:
                QMessageBox.warning(self, "无法添加素材", str(exc) or "请检查图片大小。")
                break

    def _confirm(self):
        if self.saved == self.document:
            return True
        reply = QMessageBox.question(self, "保存设计工程", "保存可继续编辑的工程吗？已导出的图片不会受到影响。",
                                     QMessageBox.StandardButton.Save | QMessageBox.StandardButton.Discard |
                                     QMessageBox.StandardButton.Cancel, QMessageBox.StandardButton.Save)
        return reply == QMessageBox.StandardButton.Discard or (reply == QMessageBox.StandardButton.Save and self.save())

    def open_file(self, path=None):
        if not path:
            path, _ = QFileDialog.getOpenFileName(self, "打开设计工程", "",
                                                   f"千千看图设计 (*.{PROJECT});;所有文件 (*)")
        if not path or not self._confirm():
            return
        try:
            doc, assets = load_project(path)
        except Exception as exc:
            QMessageBox.warning(self, "无法打开工程", str(exc) or "工程数据异常。")
            return
        self.seed = ""
        self.document, self.assets = doc, assets
        self.saved = doc.clone()
        self.filepath = Path(path)
        self.index = -1
        self.history.clear()
        self.future.clear()
        self.gallery.clearSelection()
        self.refresh()

    def save_as(self):
        return self.save(True)

    def save(self, ask=False):
        path = self.filepath
        if ask or not path:
            suggestion = path.with_suffix("." + PROJECT) if path else "新建工程." + PROJECT
            dest, _ = QFileDialog.getSaveFileName(self, "保存设计工程", str(suggestion),
                                                  f"千千看图设计 (*.{PROJECT})",
                                                  options=QFileDialog.Option.DontConfirmOverwrite)
            if not dest:
                return False
            path = Path(dest if images.suffix(dest) in PROJECT_TYPES else dest+"."+PROJECT)
        try:
            replace_existing = path.exists()
            if replace_existing and QMessageBox.question(self, "替换工程", f"保存到现有工程文件？\n{path}",
                    QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
                return False
            save_project(path, self.document, self.assets, overwrite=replace_existing)
        except Exception as exc:
            QMessageBox.warning(self, "未能保存工程", str(exc) or "请检查目标文件与磁盘空间。")
            return False
        self.filepath = path
        self.saved = self.document.clone()
        self.update_status()
        self.notice.setText("已保存工程，可以随时打开继续编辑。")
        return True

    def export_image(self):
        name = (self.filepath.with_suffix(".png") if self.filepath else "设计作品.png")
        path, selected = QFileDialog.getSaveFileName(self, "导出设计", str(name),
                            "PNG (*.png);;JPEG (*.jpg *.jpeg);;WebP (*.webp)",
                            options=QFileDialog.Option.DontConfirmOverwrite)
        if not path:
            return
        if not images.suffix(path):
            path += ".jpg" if selected.startswith("JPEG") else ".webp" if selected.startswith("WebP") else ".png"
        try:
            # Export exclusively to a new file to avoid overwriting an imported source.
            export(path, self.document, self.assets, self.multiplier.currentIndex()+1)
        except FileExistsError:
            QMessageBox.warning(self, "目标已存在", "请选择另一个文件名，保留原文件。")
            return
        except Exception as exc:
            QMessageBox.warning(self, "未能导出", str(exc) or "请检查输出尺寸及磁盘空间。")
            return
        self.update_status()
        self.notice.setText(f"已导出 {Path(path).name[:32]}")
        self.notice.setToolTip(path)

    def accept(self):
        try:
            self.result_image = images.pillow(render(self.document, self.assets, self.multiplier.currentIndex()+1))
        except Exception as exc:
            QMessageBox.warning(self, "未能生成图片", str(exc) or "请使用较低倍率。")
            return
        if not self._confirm():
            self.result_image = None
            return
        super().accept()

    def reject(self):
        if self._confirm():
            super().reject()

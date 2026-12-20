"""Two-step invoice selection and layout for the classic document reader."""
from pathlib import Path

from PySide6.QtCore import QSignalBlocker, QSize, Qt
from PySide6.QtGui import QColor, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView, QButtonGroup, QCheckBox, QComboBox, QDialog, QFileDialog, QHeaderView,
    QHBoxLayout, QLabel, QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from batch import BatchDialog, INPUT_FORMATS, MASK, natural


class InvoiceList(QDialog):
    def __init__(self, parent, path):
        super().__init__(parent)
        self.setWindowTitle("发票打印")
        self.resize(670, 440)
        self.setObjectName("invoiceList")
        self.setStyleSheet("""
            QDialog#invoiceList {background:#fff;}
            QTableWidget {background:white; color:#29374c; border:1px solid #dce2eb;
                selection-background-color:#e5efff; selection-color:#173c72;}
            QHeaderView::section {background:#f6f8fb; color:#2a3648; padding:8px; border:0;}
            QCheckBox, QLabel {color:#394960;}
            QPushButton {background:#f2f5fa; color:#254872; border:0; padding:7px 14px;}
            QTableWidget QPushButton {background:transparent; padding:3px 7px;}
            QPushButton:hover {background:#e2edff;}
            QPushButton#next {background:#4069e6; color:white; padding:8px 36px;}
            QPushButton:disabled, QPushButton#next:disabled {background:#f5f7fa; color:#9caabb;}
        """)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(12)
        self.table = QTableWidget(0, 2)
        self.table.setHorizontalHeaderLabels(["文件名", "操作"])
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.table.setColumnWidth(1, 160)
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(38)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setShowGrid(False)
        self.table.itemChanged.connect(self._sync)
        layout.addWidget(self.table)
        options = QHBoxLayout()
        self.all = QCheckBox("全选")
        self.all.setPalette(self.style().standardPalette())
        self.all.clicked.connect(self._select_all)
        self.remove = QPushButton("移除勾选")
        self.remove.setToolTip("仅移出本次打印列表，保留文件")
        self.remove.clicked.connect(lambda: self._populate([(p, False) for p, on in self.rows() if not on]))
        self.sort = QPushButton("名称 ↑")
        self.descending = False
        self.sort.clicked.connect(self._sort)
        self.info = QLabel()
        for item in (self.all, self.remove, self.sort):
            options.addWidget(item)
        options.addStretch()
        options.addWidget(self.info)
        layout.addLayout(options)
        actions = QHBoxLayout()
        self.add = QPushButton("添加发票")
        self.add.clicked.connect(self._open)
        self.next_button = QPushButton("下一步")
        self.next_button.setObjectName("next")
        self.next_button.setDefault(True)
        self.next_button.clicked.connect(self.accept)
        actions.addWidget(self.add)
        actions.addStretch()
        actions.addWidget(self.next_button)
        layout.addLayout(actions)
        self._populate([(Path(path).absolute(), True)])

    def rows(self):
        return [(Path(item.data(Qt.ItemDataRole.UserRole)), item.checkState() == Qt.CheckState.Checked)
                for item in (self.table.item(i, 0) for i in range(self.table.rowCount()))]

    def selected(self):
        return [path for path, checked in self.rows() if checked]

    def _populate(self, rows):
        with QSignalBlocker(self.table):
            self.table.setRowCount(0)
            self.table.setRowCount(len(rows))
            for i, (path, checked) in enumerate(rows):
                item = QTableWidgetItem(path.name)
                item.setData(Qt.ItemDataRole.UserRole, str(path))
                item.setToolTip(str(path))
                item.setCheckState(Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked)
                self.table.setItem(i, 0, item)
                group = QWidget()
                controls = QHBoxLayout(group)
                controls.setContentsMargins(0, 2, 0, 2)
                controls.setSpacing(1)
                for name, step in (("移除", 0), ("上移", -1), ("下移", 1)):
                    button = QPushButton(name)
                    button.setAutoDefault(False)
                    button.setEnabled(0 <= i + step < len(rows))
                    button.clicked.connect(lambda _, n=i, by=step: self._change(n, by))
                    controls.addWidget(button)
                self.table.setCellWidget(i, 1, group)
        self._sync()

    def _sync(self):
        count = len(self.selected())
        total = self.table.rowCount()
        self.all.setEnabled(bool(total))
        self.all.setTristate(0 < count < total)
        self.all.setCheckState(Qt.CheckState.Unchecked if not count else
                               Qt.CheckState.Checked if count == total else Qt.CheckState.PartiallyChecked)
        self.remove.setEnabled(bool(count))
        self.sort.setEnabled(total > 1)
        self.next_button.setEnabled(bool(count))
        self.info.setText(f"已勾选 {count} / {total} 份")

    def _select_all(self, checked):
        with QSignalBlocker(self.table):
            for i in range(self.table.rowCount()):
                self.table.item(i, 0).setCheckState(Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked)
        self._sync()

    def _change(self, index, step):
        rows = self.rows()
        target = index + step
        if not (0 <= index < len(rows) and 0 <= target < len(rows)):
            return
        item = rows.pop(index)
        if step:
            rows.insert(target, item)
        self._populate(rows)
        if rows:
            self.table.selectRow(min(target, len(rows) - 1))

    def _sort(self):
        self._populate(sorted(self.rows(), key=lambda row: natural(row[0].name), reverse=self.descending))
        self.descending = not self.descending
        self.sort.setText("名称 ↓" if self.descending else "名称 ↑")

    def _open(self):
        paths, _ = QFileDialog.getOpenFileNames(self, "添加发票", "", "文档 (*.pdf *.ofd *.ai);;" + MASK)
        if not paths:
            return
        entries = dict(self.rows())
        for name in paths:
            path = Path(name).absolute()
            if path.is_file() and path.suffix[1:].lower() in INPUT_FORMATS | {"pdf", "ofd", "ai"}:
                entries.setdefault(path, True)
        self._populate(list(entries.items()))

    def accept(self):
        chosen = self.selected()
        if not chosen:
            return
        for path in chosen:
            if not path.is_file():
                self.info.setText("文件已移走，请取消勾选或重新添加")
                self.table.selectRow([p for p, _ in self.rows()].index(path))
                return
        super().accept()

    def update_order(self, paths):
        # Keep unchecked entries when files are added or reordered in step two.
        if paths == self.selected():
            return
        rows = [(path, True) for path in paths]
        selected = set(paths)
        for i, (path, checked) in enumerate(self.rows()):
            if not checked and path not in selected:
                rows.insert(i, (path, False))
        self._populate(rows)


class InvoicePrint(BatchDialog):
    BACK = 2
    # Orientation, columns, rows and the batch engine's cell alignment.
    TEMPLATES = (
        ("纵向 · 上下两张", 0, 1, 2, 4),
        ("纵向 · 居中一张", 0, 1, 1, 4),
        ("纵向 · 靠上一张", 0, 1, 1, 7),
        ("横向 · 居中一张", 1, 1, 1, 4),
        ("横向 · 左右两张", 1, 2, 1, 4),
        ("横向 · 一页四张", 1, 2, 2, 4),
    )

    def __init__(self, parent, paths):
        super().__init__(paths, parent, mode="print")
        self.setWindowTitle("发票打印 · 排版与预览")
        self.action.hide()
        self.action.setEnabled(False)
        self.back = QPushButton("返回列表")
        self.back.clicked.connect(lambda: self.done(self.BACK))
        self.body.layout().itemAt(0).layout().insertWidget(0, self.back)
        self.print_color.setCurrentIndex(1)
        self.apply_template(0)

    def _build_print(self, form):
        super()._build_print(form)
        self.templates = QComboBox()
        self.templates.addItems([name for name, *_ in self.TEMPLATES] + ["自定义"])
        form.removeRow(0)
        form.insertRow(0, "发票模板", self.templates)
        self.layouts = QButtonGroup(self)
        row = QHBoxLayout()
        row.setSpacing(4)
        for i, (name, orientation, cols, rows, align) in enumerate(self.TEMPLATES):
            icon = QPixmap(42, 42)
            icon.fill(Qt.transparent)
            width, height = (40, 28) if orientation else (28, 40)
            x, y = (42-width)//2, (42-height)//2
            painter = QPainter(icon)
            painter.setPen(QColor("#8294aa"))
            painter.setBrush(Qt.white)
            painter.drawRect(x, y, width-1, height-1)
            for col in range(cols):
                for line in range(rows):
                    w, h = width // cols, height // rows
                    block_h = min(h-6, int((w-6)*0.65))
                    top = 3 if align == 7 else (h-block_h)//2
                    painter.fillRect(x+col*w+3, y+line*h+top, w-6, block_h, QColor("#94b9ee"))
            painter.end()
            button = QPushButton()
            button.setIcon(QIcon(icon))
            button.setIconSize(QSize(42, 42))
            button.setCheckable(True)
            button.setAutoDefault(False)
            button.setToolTip(name)
            button.setAccessibleName(name)
            button.setStyleSheet("QPushButton {padding:3px;border:1px solid transparent;}"
                                 "QPushButton:hover{border-color:#7fa9e6;}"
                                 "QPushButton:checked{border-color:#2867cf;background:#e2efff;}")
            self.layouts.addButton(button, i)
            row.addWidget(button)
        self.layouts.idClicked.connect(self.apply_template)
        form.insertRow(1, row)
        self.templates.activated.connect(self.apply_template)
        for box in (self.print_direction, self.print_align):
            box.currentIndexChanged.connect(self._custom)
        for spin in (self.print_cols, self.print_rows):
            spin.valueChanged.connect(self._custom)
        self.proof.changed.connect(self._custom)

    def _placement_changed(self):
        super()._placement_changed()
        if not self._loading_placement and hasattr(self, "templates"):
            self._custom()

    def _custom(self):
        self.templates.setCurrentIndex(len(self.TEMPLATES))
        active = self.layouts.checkedButton()
        if active:
            self.layouts.setExclusive(False)
            active.setChecked(False)
            self.layouts.setExclusive(True)

    def apply_template(self, index):
        if not 0 <= index < len(self.TEMPLATES):
            self._custom()
            return
        _, orientation, columns, rows, alignment = self.TEMPLATES[index]
        lines = self.print_lines.isChecked()
        self._print_preset(columns, rows)
        self.print_lines.setChecked(lines)
        self.print_direction.setCurrentIndex(orientation)
        self.print_align.setCurrentIndex(alignment)
        # A fresh template supersedes local positions, not page ranges or copy counts.
        self._copy_placement()
        self.templates.setCurrentIndex(index)
        self.layouts.button(index).setChecked(True)


def show(parent, path):
    listing = InvoiceList(parent, path)
    options = None
    try:
        while listing.exec() == QDialog.DialogCode.Accepted:
            selected = listing.selected()
            if options is None:
                options = InvoicePrint(parent, selected)
            else:
                options._paths = selected
                options._refresh()
            if options.exec() != InvoicePrint.BACK:
                break
            listing.update_order(options._paths)
    finally:
        listing.deleteLater()
        if options is not None:
            options.deleteLater()

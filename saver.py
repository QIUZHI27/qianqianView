"""Folder screen saver. No resident process or system changes at startup."""

import ctypes
import random
from pathlib import Path

from PySide6.QtCore import Qt, QTimer, QSettings
from PySide6.QtGui import QCursor, QPixmap
from PySide6.QtWidgets import (
    QDialog,
    QFormLayout,
    QLineEdit,
    QSpinBox,
    QCheckBox,
    QPushButton,
    QHBoxLayout,
    QFileDialog,
    QLabel,
    QMessageBox,
    QDialogButtonBox,
)
import images


def playlist(folder, shuffle=False):
    if not folder or not Path(folder).is_dir():
        return []
    paths = images.folder_files(folder)
    if shuffle:
        random.shuffle(paths)
    return paths


class Show(QDialog):
    def __init__(self, paths, interval, preview=False):
        super().__init__(None, Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint)
        self.setStyleSheet("background:black;color:#c8c8c8;")
        self.label = QLabel("请先在千千看图中选择屏保图片文件夹", self)
        self.label.setAlignment(Qt.AlignCenter)
        self.label.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.paths = list(paths)
        self.index = 0
        self.preview = preview
        self.start = QCursor.pos()
        self.setMouseTracking(True)
        self.setCursor(Qt.BlankCursor)
        self.tick = QTimer(self)
        self.tick.timeout.connect(self.advance)
        self.tick.start(1000 * min(120, max(1, interval)))
        QTimer.singleShot(0, self.advance)

    def resizeEvent(self, e):
        self.label.setGeometry(self.rect())
        super().resizeEvent(e)

    def advance(self):
        if not self.paths:
            self.tick.stop()
            return
        path = self.paths[self.index % len(self.paths)]
        self.index = (self.index + 1) % len(self.paths)
        try:
            with images.open_image(path, False) as im:
                im.draft("RGB", (self.width(), self.height()))
                img = images.ImageOps.exif_transpose(im)
                img.thumbnail((max(1, self.width()), max(1, self.height())))
                pix = QPixmap.fromImage(images.qimage(images.formats.managed(img)[0]))
            self.label.setPixmap(
                pix.scaled(self.size(), Qt.KeepAspectRatio, Qt.SmoothTransformation)
            )
        except Exception:
            self.paths.remove(path)
            self.index = max(0, self.index - 1)
            if self.paths:
                QTimer.singleShot(120, self.advance)
            else:
                self.label.setText("文件夹内没有可用图片")

    def mouseMoveEvent(self, e):
        if not self.preview and (QCursor.pos() - self.start).manhattanLength() > 6:
            self.reject()

    def mousePressEvent(self, e):
        if not self.preview:
            self.reject()

    keyPressEvent = mousePressEvent
    wheelEvent = mousePressEvent


def configure(parent=None):
    settings = parent.settings if parent else QSettings()
    current = None
    if parent and parent.path:
        current = str(Path(parent.path).parent)
    elif parent and parent.paths:
        current = str(Path(parent.paths[0]).parent)
    dlg = QDialog(parent)
    dlg.setWindowTitle("文件夹屏保")
    dlg.setMinimumWidth(520)
    form = QFormLayout(dlg)
    folder = QLineEdit(current or settings.value("saver/folder", ""))
    pick = QPushButton("选择…")
    pick.clicked.connect(
        lambda: folder.setText(
            QFileDialog.getExistingDirectory(dlg, "选择屏保文件夹", folder.text()) or folder.text()
        )
    )
    row = QHBoxLayout()
    row.addWidget(folder, 1)
    row.addWidget(pick)
    form.addRow("本地文件夹", row)
    interval = QSpinBox()
    interval.setRange(1, 120)
    interval.setValue(settings.value("saver/seconds", 6, type=int))
    interval.setSuffix(" 秒")
    form.addRow("换图间隔", interval)
    shuffle = QCheckBox("随机顺序")
    shuffle.setChecked(settings.value("saver/random", False, type=bool))
    form.addRow("", shuffle)
    desc = QLabel(
        "保存后，千千看图屏保会从此目录读取图片。首次启用请右键单击程序目录中的“千千看图.scr”，选择“安装”，再在 Windows 中设置等待时间。请保留同目录的 _internal 文件夹。"
    )
    desc.setWordWrap(True)
    form.addRow(desc)

    def run(save):
        try:
            paths = playlist(folder.text(), shuffle.isChecked())
            if not paths:
                raise ValueError("请选择含有可用图片的文件夹。")
            if save:
                settings.setValue("saver/folder", str(Path(folder.text()).resolve()))
                settings.setValue("saver/seconds", interval.value())
                settings.setValue("saver/random", shuffle.isChecked())
                settings.sync()
                dlg.accept()
            else:
                show = Show(paths, interval.value())
                show.showFullScreen()
                show.exec()
                show.deleteLater()
        except Exception as exc:
            QMessageBox.warning(dlg, "文件夹屏保", str(exc))

    actions = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
    actions.addButton("全屏预览", QDialogButtonBox.ActionRole).clicked.connect(lambda: run(False))
    actions.accepted.connect(lambda: run(True))
    actions.rejected.connect(dlg.reject)
    form.addRow(actions)
    dlg.exec()
    dlg.deleteLater()


def parse(args):
    parts = " ".join(args).lower().replace(":", " ").split()
    mode = parts[0].lstrip("-/") if parts else "c"
    handle = int(parts[1]) if len(parts) > 1 and parts[1].isdigit() else 0
    return mode, handle


def run(app, args):
    mode, hwnd = parse(args)
    if mode == "c":
        configure()
        return 0
    if mode not in ("p", "s"):
        return 2
    if mode == "p":
        from ctypes import wintypes

        user = ctypes.windll.user32
        rect = wintypes.RECT()
        target = wintypes.HWND(hwnd)
        if (
            not hwnd
            or not user.IsWindow(target)
            or not user.GetClientRect(target, ctypes.byref(rect))
        ):
            return 2
    s = QSettings()
    try:
        paths = playlist(s.value("saver/folder", ""), s.value("saver/random", False, type=bool))
    except OSError:
        paths = []
    view = Show(paths, s.value("saver/seconds", 6, type=int), mode == "p")
    if mode == "s":
        view.setGeometry(app.primaryScreen().virtualGeometry())
        view.show()
        view.activateWindow()
    else:
        child = wintypes.HWND(int(view.winId()))
        user.SetWindowLongW(child, -16, 0x40000000)
        user.SetParent(child, target)
        if user.GetParent(child) != hwnd:
            return 2
        view.show()
        user.MoveWindow(child, 0, 0, rect.right, rect.bottom, True)
        alive = QTimer(view)
        alive.timeout.connect(lambda: None if user.IsWindow(target) else app.quit())
        alive.start(500)
    return app.exec()

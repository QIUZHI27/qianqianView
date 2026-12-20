import ctypes
import sys
from datetime import datetime
from pathlib import Path
from PySide6.QtCore import Qt, QThread, Signal, QTimer
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QLabel,
    QProgressDialog,
    QMessageBox,
    QComboBox,
    QSpinBox,
    QFormLayout,
    QDialogButtonBox,
    QLineEdit,
    QHBoxLayout,
    QVBoxLayout,
    QPlainTextEdit,
    QFileDialog,
    QTableWidget,
    QTableWidgetItem,
    QAbstractItemView,
    QHeaderView,
)
from images import suffix, encode, write_checked, unique, WRITERS, qimage
from widgets import button


def size_label(n):
    if n < 1024:
        return f"{n} B"
    if n >= 1048576:
        return f"{n / 1048576:.2f} MB"
    return f"{n / 1024:.2f} KB"


class SaveAs(QDialog):
    def __init__(self, parent, image, path, frames=1, *, resize_export=False):
        super().__init__(parent)
        self.setWindowTitle("另存为 · 格式转换")
        self.unique_save = getattr(parent, "config", {}).get("unique_save", False)
        self.image = image
        self.result_path = ""
        self.path = path
        self.resize(566, 375)
        form = QFormLayout(self)
        preview = QLabel()
        copy = image.copy()
        copy.thumbnail((300, 152))
        preview.setPixmap(QPixmap.fromImage(qimage(copy)))
        form.addRow(preview)
        self.ext = QComboBox()
        formats = [x for x in WRITERS if x not in ("jpeg", "tif")]
        current = suffix(path) if path else ""
        if resize_export:
            first = ["jpg", "bmp", "png"]
            formats = first + [ext for ext in formats if ext not in first]
            # The editor normalizes RGB to RGBA. Only real transparency
            # requires a lossless default when exporting a resized copy.
            if "A" in image.getbands():
                opaque = image.getchannel("A").getextrema() == (255, 255)
            else:
                opaque = "transparency" not in image.info
            current = "jpg" if opaque else "png"
        self.ext.addItems(formats)
        self.ext.setCurrentText({"jpeg": "jpg", "tif": "tiff"}.get(current, current))
        form.addRow("输出格式", self.ext)
        self.quality = QSpinBox()
        self.quality.setRange(1, 100)
        self.quality.setValue(92)
        self.quality.setSuffix(" %")
        form.addRow("图片质量", self.quality)
        self.estimate = QLabel()
        form.addRow("预计大小", self.estimate)
        name = Path(path) if path else Path.home() / "Pictures" / "千千看图.png"
        if not name.parent.is_dir():
            name = Path.home() / name.name
        self.output = QLineEdit(
            unique(name.with_name(name.stem + "_副本." + self.ext.currentText()))
        )
        row = QHBoxLayout()
        row.addWidget(self.output)
        row.addWidget(button("浏览", self.browse))
        form.addRow("输出位置", row)
        form.addRow(
            QLabel(
                ("仅导出当前帧。 " if frames > 1 else "")
                + "导出为独立副本，移除原始 EXIF 信息。"
            )
        )
        self.box = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        self.box.accepted.connect(self.save)
        self.box.rejected.connect(self.reject)
        form.addRow(self.box)
        self.debounce = QTimer(self)
        self.debounce.setSingleShot(True)
        self.debounce.timeout.connect(self.calculate)
        self.ext.currentIndexChanged.connect(self.changed)
        self.quality.valueChanged.connect(self.changed)
        self.changed()

    def changed(self):
        ext = self.ext.currentText()
        self.quality.setEnabled(ext in ("jpg", "webp", "avif", "heic"))
        if self.output.text().strip():
            try:
                self.output.setText(
                    str(Path(self.output.text()).with_suffix("." + ext))
                )
            except ValueError:
                pass
        self.estimate.setText("计算中…")
        self.data = None
        self.debounce.start(350)

    def calculate(self):
        try:
            self.data = encode(self.image, self.ext.currentText(), self.quality.value())
            self.estimate.setText(size_label(len(self.data)))
        except Exception as e:
            self.estimate.setText(str(e)[:100])

    def browse(self):
        ext = self.ext.currentText()
        path, _ = QFileDialog.getSaveFileName(
            self, "选择输出位置", self.output.text(), f"{ext.upper()} (*.{ext})"
        )
        if path:
            self.output.setText(path)

    def save(self):
        try:
            self.debounce.stop()
            dst = Path(self.output.text().strip()).absolute()
            if suffix(dst) != self.ext.currentText():
                raise ValueError("请让文件名后缀与输出格式一致。")
            if self.unique_save and dst.exists():
                dst = Path(unique(dst))
                self.output.setText(str(dst))
            if self.path and dst.resolve() == Path(self.path).resolve():
                raise ValueError("请使用不同的文件名，保留原文件。")
            replace = dst.exists()
            if (
                replace
                and QMessageBox.question(
                    self,
                    "替换已有文件",
                    f"确认替换 {dst}？",
                    QMessageBox.Yes | QMessageBox.No,
                    QMessageBox.No,
                )
                != QMessageBox.Yes
            ):
                return
            if not self.data:
                self.calculate()
            if not self.data:
                raise ValueError(self.estimate.text())
            write_checked(dst, self.data, replace)
            self.result_path = str(dst)
            self.accept()
        except Exception as e:
            QMessageBox.warning(self, "无法保存", str(e))


def info_dialog(parent, path, image, photo):
    from PySide6.QtWidgets import QTabWidget

    dlg = QDialog(parent)
    dlg.setWindowTitle("图片信息")
    dlg.resize(560, 440)
    layout = QVBoxLayout(dlg)
    tabs = QTabWidget()
    layout.addWidget(tabs)
    general = {
        "图片名": Path(path).name if path else "临时图片",
        "图片类型": photo.kind if photo else "内存图像",
        "图片尺寸": f"{image.width} × {image.height} 像素",
        "颜色模式": image.mode,
    }
    if path:
        st = Path(path).stat()
        general.update({"大小": f"{size_label(st.st_size)}  ({st.st_size:,} 字节)",
                        "创建时间": str(datetime.fromtimestamp(getattr(st, "st_birthtime", st.st_ctime)))[:19],
                        "修改时间": str(datetime.fromtimestamp(st.st_mtime))[:19],
                        "图片位置": str(Path(path).parent)})
    if photo:
        general["帧数"] = str(photo.frames)
        if photo.color_status:
            general["色彩管理"] = photo.color_status
    exif = dict(photo.exif) if photo else {}
    for title, data in (("常规", general), ("EXIF", exif)):
        if not data:
            empty = QLabel("这张图片没有可读取的 EXIF 信息")
            empty.setAlignment(Qt.AlignCenter)
            tabs.addTab(empty, title)
            continue
        table = QTableWidget(len(data), 2)
        table.setHorizontalHeaderLabels(["属性", "值"])
        table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        table.setColumnWidth(0, 158)
        table.verticalHeader().hide()
        table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        table.setAlternatingRowColors(True)
        for i, (k, v) in enumerate(data.items()):
            table.setItem(i, 0, QTableWidgetItem(str(k)))
            item = QTableWidgetItem(str(v))
            item.setToolTip(str(v))
            table.setItem(i, 1, item)
        tabs.addTab(table, title)
    actions = QHBoxLayout()
    actions.addWidget(button("复制详情", lambda: QApplication.clipboard().setText(
        "\n".join(f"{k}    {v}" for k, v in [*general.items(), *exif.items()]))))
    actions.addStretch()
    actions.addWidget(button("关闭", dlg.accept, primary=True))
    layout.addLayout(actions)
    return dlg


def properties(parent, path, image, photo):
    dlg = info_dialog(parent, path, image, photo)
    try:
        dlg.exec()
    finally:
        dlg.deleteLater()


class VisionJob(QThread):
    done = Signal(object, str)

    def run(self):
        try:
            import vision

            if self.cutout:
                self.output = vision.remove_background(self.image)
            elif hasattr(self, "regions"):
                self.output = vision.recognize(self.image, regions=self.regions)
            else:
                self.output = vision.recognize(self.image)
        except Exception as e:
            self.error = str(e)


def ai(parent, image, cutout):
    dlg = QProgressDialog("正在使用本机 GPU 处理…", None, 0, 0, parent)
    dlg.setWindowTitle("智能抠图" if cutout else "提取文字")
    dlg.setWindowModality(Qt.ApplicationModal)
    dlg.setWindowFlag(Qt.WindowCloseButtonHint, False)
    dlg.setMinimumDuration(0)
    job = VisionJob(parent)
    job.image = image
    job.cutout = cutout
    job.output = None
    job.error = ""
    job.finished.connect(dlg.accept)
    job.start()
    dlg.exec()
    job.wait()
    job.deleteLater()
    dlg.deleteLater()
    if job.error:
        raise RuntimeError(job.error)
    if cutout:
        return job.output
    dlg = QDialog(parent)
    dlg.setWindowTitle("提取文字 · 本机 DirectML")
    dlg.resize(600, 440)
    col = QVBoxLayout(dlg)
    text = QPlainTextEdit(job.output)
    text.setPlaceholderText("没有找到清晰文字。可以先旋转或裁剪图片，再试一次。")
    col.addWidget(text)
    row = QHBoxLayout()

    def save():
        name, _ = QFileDialog.getSaveFileName(
            dlg, "导出文本", "识别结果.txt", "文本 (*.txt)"
        )
        if name:
            try:
                with open(name, "w", encoding="utf-8-sig") as f:
                    f.write(text.toPlainText())
            except OSError as exc:
                QMessageBox.warning(dlg, "导出失败", str(exc))

    row.addWidget(button("导出文本", save))
    row.addStretch()
    row.addWidget(
        button(
            "复制全部",
            lambda: QApplication.clipboard().setText(text.toPlainText()),
            primary=True,
        )
    )
    row.addWidget(button("关闭", dlg.accept))
    col.addLayout(row)
    dlg.exec()
    dlg.deleteLater()


def music(path=None, *, command="open", volume=75, device="slideshow_audio"):
    """Control only the MCI device created by this window."""
    if not device.isalnum():
        raise ValueError("音乐播放器名称无效")
    if sys.platform != "win32":
        if path:
            raise OSError("背景音乐需要 Windows 播放组件")
        return
    send = ctypes.windll.winmm.mciSendStringW
    level = max(0, min(100, int(volume))) * 10
    volume_cmd = f"setaudio {device} volume to {level}"
    if command in ("pause", "resume", "volume"):
        cmd = volume_cmd if command == "volume" else f"{command} {device}"
        if send(cmd, None, 0, None):
            raise OSError("播放器无法调节音乐。")
        return
    if command != "open":
        raise ValueError("未知音乐操作")
    send(f"close {device}", None, 0, None)
    if not path:
        return
    p = Path(path)
    if not p.is_file() or '"' in str(path) or suffix(p) not in ("mp3", "wav", "wma"):
        raise ValueError("找不到可播放的音乐文件")
    for cmd in (
        f'open "{p.resolve()}" type mpegvideo alias {device}',
        volume_cmd,
        f"play {device} repeat",
    ):
        if send(cmd, None, 0, None):
            send(f"close {device}", None, 0, None)
            raise OSError("系统播放器无法播放该文件，请换用其他音乐。")


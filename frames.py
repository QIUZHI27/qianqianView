"""Non-destructive frame editing and checked, full-canvas animation output."""
from __future__ import annotations

import io
import math
import struct
import zlib
from dataclasses import dataclass
from pathlib import Path

from PIL import GifImagePlugin, Image
from PySide6.QtCore import QSize, Qt, QTimer
from PySide6.QtGui import QIcon, QPixmap
from PySide6.QtWidgets import (
    QComboBox, QDialog, QFileDialog, QHBoxLayout, QLabel, QListWidget, QListWidgetItem,
    QMessageBox, QProgressDialog, QPushButton, QSpinBox, QVBoxLayout,
)

import images
from editor import EditorDialog


MAX_FRAMES = 2000
MAX_PIXELS = 64 * 1024 * 1024  # 256 MiB of decoded RGBA, excluding transient work buffers
MAX_SINGLE = 16 * 1024 * 1024
FORMATS = {".gif": "GIF", ".apng": "PNG", ".png": "PNG", ".webp": "WEBP"}


def frame_bounds(size, count=1):
    w, h = size
    if min(w, h) < 1 or max(w, h) > 8192 or w * h > MAX_SINGLE:
        raise ValueError("单帧过大，最长边需在 8192 像素以内，单帧最多 1677 万像素。")
    if count < 1 or count > MAX_FRAMES or w * h * count > MAX_PIXELS:
        raise ValueError("帧数或内存超限。最多 2000 帧，解码画布合计不超过 256 MiB。")


def _fit(image, size):
    frame_bounds(image.size)
    frame = image.convert("RGBA")
    if frame.size != size:
        frame.thumbnail(size, Image.Resampling.LANCZOS)
        canvas = Image.new("RGBA", size)
        canvas.paste(frame, ((size[0] - frame.width) // 2, (size[1] - frame.height) // 2))
        frame = canvas
    frame.info.clear()
    return frame


@dataclass
class Frame:
    image: Image.Image
    delay: int


class Animation:
    def __init__(self, path, progress=None):
        self.path = Path(path).resolve()
        self.frames = []
        self.warnings = []
        self.changed = False
        with Image.open(self.path) as source:
            self.size = source.size
            frame_bounds(self.size)
            self.format = source.format
            start = int(bool(source.info.get("default_image")) and source.format == "PNG")
            if start:
                self.warnings.append("静态封面不参与动画，另存时只保留播放帧。")
            count = getattr(source, "n_frames", 1) - start
            if count < 2:
                raise ValueError("需要至少两帧的文件。制作新动图请使用批量工具。")
            frame_bounds(self.size, count)
            self.plays = _plays(source)
            if not 0 <= self.plays <= 65535:
                raise ValueError("源文件的播放次数超出支持范围。")
            for n in range(count):
                if progress:
                    progress(n, count)
                source.seek(n + start)
                frame_bounds(source.size)
                source.load()  # WebP timing is available only after decoding this frame.
                delay = source.info.get("duration", 100)
                if not delay:
                    delay = 100
                    if "零时长帧按 100 毫秒预览和保存。" not in self.warnings:
                        self.warnings.append("零时长帧按 100 毫秒预览和保存。")
                if not math.isfinite(delay) or delay < 0 or delay > 65535:
                    raise ValueError(f"第 {n + 1} 帧时长超出 1 至 65535 毫秒范围。")
                if source.size != self.size and "尺寸不同的帧按首帧画布居中放置。" not in self.warnings:
                    self.warnings.append("尺寸不同的帧按首帧画布居中放置。")
                self.frames.append(Frame(_fit(source, self.size), max(1, round(delay))))

    def move(self, index, new_index):
        if not (0 <= index < len(self.frames) and 0 <= new_index < len(self.frames)):
            raise IndexError("帧位置越界")
        if index != new_index:
            self.frames.insert(new_index, self.frames.pop(index))
            self.changed = True

    def duplicate(self, index):
        frame_bounds(self.size, len(self.frames) + 1)
        frame = self.frames[index]
        self.frames.insert(index + 1, Frame(frame.image.copy(), frame.delay))
        self.changed = True

    def delete(self, index):
        if len(self.frames) <= 2:
            raise ValueError("动图至少需要两帧。")
        del self.frames[index]
        self.changed = True

    def replace(self, index, image):
        self.frames[index].image = _fit(image, self.size)
        self.changed = True

    def set_delay(self, index, ms):
        if not isinstance(ms, int) or not 1 <= ms <= 65535:
            raise ValueError("帧时长必须为 1 至 65535 毫秒。")
        if self.frames[index].delay != ms:
            self.frames[index].delay = ms
            self.changed = True

    def save(self, path, progress=None):
        from batch import export_file
        path = Path(path).resolve()
        if path == self.path or path.exists():
            raise FileExistsError("为保护源文件和现有结果，请另选新文件名。")
        fmt = FORMATS.get(path.suffix.lower())
        if fmt is None:
            raise ValueError("请选择 GIF、APNG 或 WebP 格式。")
        # batch.export_file publishes the staged file only after validation.
        final = export_file(path.parent, path.name, lambda file: self.write(file, fmt, progress))
        self.changed = False
        return final

    def write(self, file, fmt, progress=None):
        """Encode and verify an empty, readable and seekable staging file."""
        if fmt == "APNG":
            fmt = "PNG"
        if fmt not in FORMATS.values():
            raise ValueError("请选择 GIF、APNG 或 WebP 格式。")
        frame_bounds(self.size, len(self.frames))
        if len(self.frames) < 2 or not 0 <= self.plays <= 65535:
            raise ValueError("播放次数或动画帧数无效。")
        if any(f.image.size != self.size or f.image.mode != "RGBA" or not isinstance(f.delay, int) or
               not 1 <= f.delay <= 65535 for f in self.frames):
            raise ValueError("帧的尺寸、色彩模式或时间不一致，请重新打开。")

        if file.tell() != 0 or file.seek(0, 2) != 0:
            raise ValueError("动画输出流必须为空。")
        emit = {"GIF": _gif, "PNG": _apng, "WEBP": _webp}[fmt]
        total = len(self.frames) * 2
        emit(file, self, lambda n: progress(n, total) if progress else None)
        file.flush()
        file.seek(0)
        with Image.open(file) as check:
            if (check.format != fmt or check.size != self.size or
                    check.n_frames != len(self.frames) or _plays(check) != self.plays):
                raise OSError("导出回读未通过，格式、尺寸、帧数或循环次数发生变化。")
            for i, frame in enumerate(self.frames):
                if progress:
                    progress(i + len(self.frames), total)
                check.seek(i)
                check.load()
                expected = _gif_delay(frame.delay) if fmt == "GIF" else frame.delay
                if abs(check.info.get("duration", -1) - expected) > 0.5:
                    raise OSError(f"第 {i + 1} 帧的导出时长不符。")
        file.seek(0, 2)


def _plays(source):
    if source.format == "GIF":
        count = source.info.get("loop")
        return 1 if count is None else (0 if count == 0 else count + 1)
    return int(source.info.get("loop", 0))


def _gif_delay(ms):
    # The editor accepts 1..65535 ms. GIF stores integral centiseconds.
    return min(65530, max(10, (ms + 5) // 10 * 10))


# Pillow's high-level save_all coalesces equal adjacent frames for all three
# codecs. Keep each encoded frame and its timing in its own container record.
def _gif(file, project, tick):
    for i, frame in enumerate(project.frames):
        tick(i)
        indexed = frame.image.convert("RGB").quantize(colors=255)
        indexed.putpalette(((indexed.getpalette() or [])[:765] + [0] * 768)[:768])
        mask = frame.image.getchannel("A").point(lambda a: 255 if a < 128 else 0)
        indexed.paste(255, mask=mask)
        if i == 0:
            info = {"optimize": False, "transparency": 255, "background": 255}
            if project.plays != 1:
                info["loop"] = max(0, project.plays - 1)
            file.writelines(GifImagePlugin.getheader(indexed, info=info)[0])
        file.writelines(GifImagePlugin.getdata(
            indexed, include_color_table=i != 0, disposal=2, transparency=255,
            duration=_gif_delay(frame.delay), optimize=False))
    file.write(b";")


def _apng(file, project, tick):
    def chunk(kind, data):
        file.write(struct.pack(">I", len(data)))
        file.write(kind)
        file.write(data)
        file.write(struct.pack(">I", zlib.crc32(data, zlib.crc32(kind))))

    width, height = project.size
    file.write(b"\x89PNG\r\n\x1a\n")
    chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0))
    chunk(b"acTL", struct.pack(">II", len(project.frames), project.plays))
    sequence = 0
    for i, frame in enumerate(project.frames):
        tick(i)
        chunk(b"fcTL", struct.pack(">IIIIIHHBB", sequence, width, height, 0, 0, frame.delay, 1000, 0, 0))
        sequence += 1
        stream = io.BytesIO()
        frame.image.save(stream, format="PNG", compress_level=4)
        stream.seek(8)
        while True:
            size, kind = struct.unpack(">I4s", stream.read(8))
            data = stream.read(size)
            stream.read(4)
            if kind == b"IEND":
                break
            if kind != b"IDAT":
                continue
            if i:
                chunk(b"fdAT", struct.pack(">I", sequence) + data)
                sequence += 1
            else:
                chunk(b"IDAT", data)
    chunk(b"IEND", b"")


def _webp(file, project, tick):
    def chunk(kind, data):
        file.write(kind + struct.pack("<I", len(data)))
        file.write(data)
        if len(data) % 2:
            file.write(b"\0")

    size = b"".join((n - 1).to_bytes(3, "little") for n in project.size)
    file.write(b"RIFF\0\0\0\0WEBP")
    alpha = any(f.image.getchannel("A").getextrema()[0] < 255 for f in project.frames)
    chunk(b"VP8X", struct.pack("<I", 0x12 if alpha else 0x02) + size)
    chunk(b"ANIM", struct.pack("<IH", 0, project.plays))
    for i, frame in enumerate(project.frames):
        tick(i)
        stream = io.BytesIO()
        frame.image.save(stream, format="WEBP", lossless=True, exact=True, method=3)
        data = stream.getvalue()
        if data[8:16] != b"WEBPVP8L":
            raise OSError("当前 WebP 编码器未输出可用的无损图像。")
        # No blending: even fully transparent pixels replace the previous frame.
        chunk(b"ANMF", bytes(6) + size + frame.delay.to_bytes(3, "little") + b"\x02" + data[12:])
    length = file.tell()
    file.seek(4)
    file.write(struct.pack("<I", length - 8))
    file.seek(length)


def _button(text, callback, tip=""):
    button = QPushButton(text)
    button.setAutoDefault(False)
    button.clicked.connect(callback)
    if tip:
        button.setToolTip(tip)
    return button


def _run_progress(parent, title, operation):
    progress = QProgressDialog(title, "取消", 0, 100, parent)
    progress.setWindowModality(Qt.WindowModality.WindowModal)
    progress.setMinimumDuration(400)
    progress.setAutoClose(False)

    def tick(index, total):
        progress.setMaximum(total)
        progress.setValue(index)
        if progress.wasCanceled():
            raise InterruptedError("已取消，未写入输出文件。")

    try:
        return operation(tick)
    finally:
        progress.close()
        progress.deleteLater()


def _pixmap(image, width, height):
    im = image
    if image.width > width or image.height > height:
        scale = min(width / image.width, height / image.height)
        size = max(1, round(image.width * scale)), max(1, round(image.height * scale))
        im = image.resize(size, Image.Resampling.BILINEAR)
    return QPixmap.fromImage(images.qimage(im))


class FrameDialog(QDialog):
    def __init__(self, project, parent=None):
        super().__init__(parent)
        self.project = project
        self.output = None
        self.timer = QTimer(self, singleShot=True)
        self.timer.timeout.connect(self._advance)
        self.playing = False
        self.rounds = 0
        self.setWindowTitle(f"多帧编辑  ·  {project.path.name}")
        self.setWindowFlag(Qt.WindowType.WindowMaximizeButtonHint, True)
        self.resize(1010, 675)
        self.setMinimumSize(790, 440)
        self.setObjectName("frameDialog")
        self.setStyleSheet("""
          #frameDialog { background: #15191f; color: #e1e8f0; }
          #frameDialog QLabel { color: #ced8e3; }
          #frameDialog QListWidget { border: none; background:#1b222b; color:#c7d0db; }
          #frameDialog QListWidget::item {padding:6px; border-radius:5px;}
          #frameDialog QListWidget::item:selected {background:#214239; color:#87e7ca;}
          #frameDialog QPushButton {background:#2b333e; border:0; border-radius:5px;
                                    padding:7px 10px; color:#e0eaf5;}
          #frameDialog QPushButton:hover {background:#334351;}
          #frameDialog QPushButton:disabled {color:#748493;}
          #frameDialog QPushButton#writeAll {background:#61d1b2; color:#0f2924; font-weight:600;}
        """)
        body = QVBoxLayout(self)
        body.setContentsMargins(16, 14, 16, 14)
        body.setSpacing(12)
        self.summary = QLabel()
        body.addWidget(self.summary)
        center = QHBoxLayout()
        self.strip = QListWidget()
        self.strip.setFixedWidth(204)
        self.strip.setSpacing(2)
        self.strip.setIconSize(QSize(72, 54))
        self.strip.currentRowChanged.connect(self._selected)
        self.strip.itemDoubleClicked.connect(lambda _: self.edit_one())
        center.addWidget(self.strip)
        self.preview = QLabel()
        self.preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.preview.setStyleSheet("background:#0d1116; border-radius:6px")
        self.preview.setMinimumSize(1, 1)
        from PySide6.QtWidgets import QSizePolicy
        self.preview.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Ignored)
        center.addWidget(self.preview, 1)
        body.addLayout(center, 1)

        tools = QHBoxLayout()
        self.play_button = _button("播放预览", self.toggle_play)
        self.up = _button("上移", lambda: self.shift(-1))
        self.down = _button("下移", lambda: self.shift(1))
        self.remove = _button("删除帧", self.delete)
        for button in (self.play_button, self.up, self.down, _button("重复帧", self.duplicate),
                       self.remove, _button("编辑此帧", self.edit_one, "改变尺寸后等比缩小或居中留透明边")):
            tools.addWidget(button)
        tools.addStretch()
        tools.addWidget(QLabel("时长"))
        self.delay = QSpinBox()
        self.delay.setRange(1, 65535)
        self.delay.setSuffix(" ms")
        self.delay.setKeyboardTracking(False)
        self.delay.valueChanged.connect(self._set_delay)
        tools.addWidget(self.delay)
        tools.addWidget(_button("应用到全部", self.apply_all))
        body.addLayout(tools)

        bottom = QHBoxLayout()
        bottom.addWidget(QLabel("播放次数"))
        self.plays = QSpinBox()
        self.plays.setRange(0, 65535)
        self.plays.setSpecialValueText("无限")
        self.plays.setValue(project.plays)
        self.plays.valueChanged.connect(self._set_plays)
        bottom.addWidget(self.plays)
        bottom.addStretch()
        self.format = QComboBox()
        self.format.addItem("GIF  ·  255 色", ".gif")
        self.format.addItem("APNG  ·  无损", ".apng")
        self.format.addItem("WebP  ·  无损", ".webp")
        self.format.setCurrentIndex({"GIF": 0, "PNG": 1, "WEBP": 2}.get(project.format, 1))
        self.format.currentIndexChanged.connect(self._hint)
        bottom.addWidget(self.format)
        save = _button("另存整个动画", self.save)
        save.setObjectName("writeAll")
        bottom.addWidget(save)
        bottom.addWidget(_button("关闭", self.reject))
        body.addLayout(bottom)
        self.hint = QLabel()
        self.hint.setWordWrap(True)
        body.addWidget(self.hint)
        self._hint()
        self.strip.blockSignals(True)
        for i, frame in enumerate(project.frames):
            item = QListWidgetItem(self.strip)
            item.setIcon(QIcon(_pixmap(frame.image, 72, 54)))
            self._label(i)
        self.strip.blockSignals(False)
        self.strip.setCurrentRow(0)

    def _hint(self):
        text = ("GIF 时长取最近的 10 毫秒，最短 10 毫秒。半透明像素会变成透明或不透明。"
                if self.format.currentIndex() == 0 else "完整保存所有播放帧和逐帧时长。")
        self.hint.setText(text + "  " + " ".join(self.project.warnings))

    def _label(self, i):
        self.strip.item(i).setText(f"第 {i + 1} 帧\n{self.project.frames[i].delay} ms")

    def _summary(self):
        frames = self.project.frames
        w, h = self.project.size
        duration = sum(f.delay for f in frames) / 1000
        self.summary.setText(f"{w} × {h} px     ·     第 {self.strip.currentRow() + 1} / {len(frames)} 帧"
                             f"     ·     每轮 {duration:.3f} 秒"
                             + ("     ·     尚未保存" if self.project.changed else ""))

    def _selected(self, row):
        if row < 0:
            return
        self.delay.blockSignals(True)
        self.delay.setValue(self.project.frames[row].delay)
        self.delay.blockSignals(False)
        self.up.setEnabled(row > 0)
        self.down.setEnabled(row < len(self.project.frames) - 1)
        self.remove.setEnabled(len(self.project.frames) > 2)
        self._summary()
        self._paint()
        if self.playing:
            self.timer.start(self.delay.value())

    def _paint(self):
        i = self.strip.currentRow()
        if i < 0:
            return
        image = self.project.frames[i].image
        pixmap = _pixmap(image, max(1, self.preview.width()), max(1, self.preview.height()))
        self.preview.setPixmap(pixmap)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "preview"):
            self._paint()

    def stop(self):
        self.timer.stop()
        self.playing = False
        self.play_button.setText("播放预览")

    def toggle_play(self):
        if self.playing:
            self.stop()
            return
        self.playing = True
        self.rounds = 0
        self.play_button.setText("暂停")
        self.strip.setCurrentRow(0)
        self.timer.start(self.project.frames[0].delay)

    def _advance(self):
        if not self.playing:
            return
        row = (self.strip.currentRow() + 1) % len(self.project.frames)
        if not row:
            self.rounds += 1
            if self.project.plays and self.rounds >= self.project.plays:
                self.stop()
                return
        self.strip.setCurrentRow(row)

    def _set_delay(self, ms):
        self.stop()
        i = self.strip.currentRow()
        self.project.set_delay(i, ms)
        self._label(i)
        self._summary()

    def _set_plays(self, value):
        self.stop()
        self.project.plays = value
        self.project.changed = True
        self._summary()

    def apply_all(self):
        self.stop()
        for i in range(len(self.project.frames)):
            self.project.set_delay(i, self.delay.value())
            self._label(i)
        self._summary()

    def shift(self, delta):
        self.stop()
        i = self.strip.currentRow()
        j = i + delta
        if not 0 <= j < len(self.project.frames):
            return
        self.project.move(i, j)
        self.strip.blockSignals(True)
        self.strip.insertItem(j, self.strip.takeItem(i))
        self._label(i)
        self._label(j)
        self.strip.setCurrentRow(j)
        self.strip.blockSignals(False)
        self._selected(j)

    def duplicate(self):
        self.stop()
        i = self.strip.currentRow()
        try:
            self.project.duplicate(i)
        except (ValueError, MemoryError) as exc:
            QMessageBox.warning(self, "无法重复帧", str(exc) or "可用内存不足")
            return
        self.strip.insertItem(i + 1, self.strip.item(i).clone())
        for j in range(i + 1, len(self.project.frames)):
            self._label(j)
        self.strip.setCurrentRow(i + 1)

    def delete(self):
        self.stop()
        i = self.strip.currentRow()
        if len(self.project.frames) <= 2:
            return
        self.strip.blockSignals(True)
        self.project.delete(i)
        self.strip.takeItem(i)
        for j in range(i, len(self.project.frames)):
            self._label(j)
        self.strip.setCurrentRow(min(i, len(self.project.frames) - 1))
        self.strip.blockSignals(False)
        self._selected(self.strip.currentRow())

    def edit_one(self):
        self.stop()
        i = self.strip.currentRow()
        try:
            dialog = EditorDialog(self.project.frames[i].image.copy(), self)
            try:
                if dialog.exec() != QDialog.DialogCode.Accepted:
                    return
                self.project.replace(i, dialog.result_image)
                if dialog.result_image.size != self.project.size:
                    self.hint.setText("已按原画布等比缩小或居中留透明边，其他帧尺寸未改变。")
                self.strip.item(i).setIcon(QIcon(_pixmap(self.project.frames[i].image, 72, 54)))
                self._selected(i)
            finally:
                dialog.deleteLater()
        except Exception as exc:
            QMessageBox.warning(self, "编辑失败", str(exc) or "可用内存不足")

    def save(self):
        self.stop()
        ext = self.format.currentData()
        source = self.project.path
        suggestion = images.unique(source.with_name(source.stem + "_动画" + ext))
        path, _ = QFileDialog.getSaveFileName(self, "另存整个动画", str(suggestion), f"动画 (*{ext})",
                                               options=QFileDialog.Option.DontConfirmOverwrite)
        if not path:
            return
        if not path.lower().endswith(ext):
            path += ext
        try:
            self.output = _run_progress(self, "正在写入并逐帧验证", lambda tick: self.project.save(path, tick))
        except InterruptedError:
            self.hint.setText("已取消，未写入输出文件。")
        except Exception as exc:
            QMessageBox.warning(self, "保存失败", str(exc) or "内存不足，请减少帧数。")
        else:
            self._summary()
            self.hint.setText(f"已保存 {len(self.project.frames)} 帧到 {self.output}")

    def reject(self):
        self.stop()
        if self.project.changed and QMessageBox.question(
                self, "放弃修改", "仍有未保存的修改。确认放弃并关闭？",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
            return
        super().reject()


def edit_frames(path, parent=None):
    try:
        project = _run_progress(parent, "正在读取多帧文件", lambda tick: Animation(path, tick))
    except InterruptedError:
        return None
    dialog = FrameDialog(project, parent)
    try:
        dialog.exec()
        return dialog.output
    finally:
        dialog.stop()
        dialog.deleteLater()

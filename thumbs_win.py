"""Opt-in per-user Explorer thumbnail support. Importing this module writes nothing."""

from __future__ import annotations

import json
import struct
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

from images import RAW

CLSID = "{CA4127CA-D3D6-4292-87A3-A102D7436B96}"
THUMBNAIL = "{E357FCCD-A995-4576-B01F-234630154E96}"
CLASS = "CLSID\\" + CLSID
SERVER = CLASS + r"\InprocServer32"
LABEL = "千千看图缩略图（64 位）"
OWNER = (CLASS, "千千看图.缩略图.安装记录")
GROUPS = {
    "Photoshop 文档": ("psd", "psb"),
    "相机 RAW / CR3": tuple(sorted(RAW | {"cr3"})),
    "PDF 与兼容 PDF 的 AI": ("pdf", "ai"),
    "TIFF": ("tif", "tiff"),
    "WebP（需系统解码器）": ("webp",),
    "TBI（限可识别的图片流）": ("tbi",),
}
EXTENSIONS = frozenset(x for group in GROUPS.values() for x in group)
ROOT = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
DLL = ROOT / "thumbs" / "千千看图缩略图.dll"
CLIENT = DLL.with_name("千千看图缩略图检测.exe")


def handler(ext):
    if ext not in EXTENSIONS:
        raise ValueError("不支持的缩略图格式。")
    return ("." + ext + "\\shellex\\" + THUMBNAIL, "")


def preview(path, size=256, client=CLIENT):
    """Return (width, height, premultiplied BGRA) from a private, direct COM client."""
    path = Path(path).resolve(strict=True)
    if not path.is_file() or not 1 <= size <= 2048:
        raise ValueError("文件或尺寸无效。")
    if path.stat().st_size > 256 * 1024**2:
        raise ValueError("缩略图输入不能超过 256 MiB。")
    try:
        proc = subprocess.run(
            [str(client), str(path), str(size)],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NO_WINDOW,
            timeout=15,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise TimeoutError("预览超时，已停止测试进程。") from exc
    if proc.returncode or len(proc.stdout) < 12:
        raise ValueError(
            f"未生成缩略图。请检查文件、格式及解码器。测试代码 {proc.returncode}"
        )
    magic, width, height = struct.unpack_from("<4sII", proc.stdout)
    if (
        magic != b"LV32"
        or not (0 < width <= size and 0 < height <= size)
        or len(proc.stdout) != 12 + 4 * width * height
    ):
        raise ValueError("缩略图尺寸或数据无效。")
    return width, height, proc.stdout[12:]


class _Registry:
    """Only write individual values in HKCU. Never delete subtrees or defaults of a file type."""

    def read(self, row, merged=False):
        import winreg as w

        key, name = row
        root = w.HKEY_CLASSES_ROOT if merged else w.HKEY_CURRENT_USER
        path = key if merged else "Software\\Classes\\" + key
        try:
            with w.OpenKey(root, path, 0, w.KEY_READ | w.KEY_WOW64_64KEY) as handle:
                value, kind = w.QueryValueEx(handle, name)
                return value if kind == w.REG_SZ else (value, kind)
        except FileNotFoundError:
            return None

    def exists(self, key, merged=False):
        import winreg as w

        root = w.HKEY_CLASSES_ROOT if merged else w.HKEY_CURRENT_USER
        path = key if merged else "Software\\Classes\\" + key
        try:
            with w.OpenKey(root, path, 0, w.KEY_READ | w.KEY_WOW64_64KEY):
                return True
        except FileNotFoundError:
            return False

    def write(self, row, expected, value):
        import winreg as w

        key, name = row
        path = "Software\\Classes\\" + key
        access = w.KEY_SET_VALUE | w.KEY_QUERY_VALUE | w.KEY_WOW64_64KEY
        open_key = w.OpenKey if value is None else w.CreateKeyEx
        with open_key(w.HKEY_CURRENT_USER, path, 0, access) as handle:
            if self.read(row) != expected:
                raise RuntimeError("登记项被其他程序更改，请重新检查。")
            if value is None:
                w.DeleteValue(handle, name)
            else:
                w.SetValueEx(handle, name, 0, w.REG_SZ, value)

    def remove_empty(self, key):
        import winreg as w

        path = "Software\\Classes\\" + key
        try:
            with w.OpenKey(
                w.HKEY_CURRENT_USER, path, 0, w.KEY_READ | w.KEY_WOW64_64KEY
            ) as handle:
                count, values, _ = w.QueryInfoKey(handle)
                if count or values:
                    return
            w.DeleteKeyEx(w.HKEY_CURRENT_USER, path, w.KEY_WOW64_64KEY)
        except FileNotFoundError:
            pass


def _allowed_keys():
    keys = {CLASS, SERVER}
    for ext in EXTENSIONS:
        key = handler(ext)[0]
        keys.update((key, key.rsplit("\\", 1)[0], "." + ext))
    return keys


def _record(reg, dll):
    original = reg.read(OWNER)
    if original is None:
        if reg.exists(CLASS, merged=True):
            raise ValueError("同一类标识已存在且不属于此安装，未作更改。")
        return original, set(), set()
    try:
        state = json.loads(original)
        if not isinstance(state["dll"], str) or Path(state["dll"]) != dll:
            raise ValueError("位置不匹配")
        types, keys = set(state["extensions"]), set(state["created"])
        if not types <= EXTENSIONS or not keys <= _allowed_keys():
            raise ValueError("登记范围无效")
    except (KeyError, ValueError, TypeError) as exc:
        raise ValueError("登记记录异常或来自其他安装，请从原位置撤销。") from exc
    return original, types, keys


@dataclass
class Changes:
    affected: list
    skipped: list
    writes: int


def configure(reg, dll, selected=(), remove=False):
    """Pure registration policy over an injected store. Used with a memory fake in tests."""
    dll = Path(dll)
    if not dll.is_absolute() or dll.name.lower() != DLL.name.lower():
        raise ValueError("请使用原始安装位置的缩略图组件。")
    if not remove and not dll.is_file():
        raise ValueError("缺少千千看图缩略图组件，请检查安装目录。")
    original, owned, keys = _record(reg, dll)
    choices = owned.copy() if remove else set(selected)
    if not choices <= EXTENSIONS or (not remove and not choices):
        raise ValueError("请选择需要启用或修复的格式。")
    if remove and original is None:
        return Changes([], [], 0)
    class_rows = [
        ((CLASS, ""), LABEL),
        ((SERVER, ""), str(dll)),
        ((SERVER, "ThreadingModel"), "Apartment"),
    ]
    operations, skipped, affected = [], [], []
    for row, value in class_rows:
        before = reg.read(row)
        if before is not None and before != value:
            raise ValueError("组件的类登记已被更改，已保留现状。")
        if not remove and before is None:
            if reg.read(row, merged=True) is not None:
                raise ValueError("检测到其他安装的类登记，已保留现状。")
            operations.append((row, None, value))
    for ext in sorted(choices):
        row = handler(ext)
        old = reg.read(row)
        if remove:
            if old == CLSID:
                operations.append((row, CLSID, None))
                affected.append(ext)
            elif old is not None:
                skipped.append(ext)
        elif old == CLSID and ext in owned:
            continue
        elif old is not None or reg.read(row, merged=True) is not None:
            skipped.append(ext)
        else:
            operations.append((row, None, CLSID))
            owned.add(ext)
            affected.append(ext)
    new_keys = set()
    if remove:
        for row, value in reversed(class_rows):
            if reg.read(row) == value:
                operations.append((row, value, None))
        operations.append((OWNER, original, None))
    elif not owned:
        return Changes([], skipped, 0)
    else:
        for (key, _), _, _ in operations:
            while key in _allowed_keys():
                if not reg.exists(key):
                    new_keys.add(key)
                if "\\" not in key:
                    break
                key = key.rsplit("\\", 1)[0]
        state = json.dumps(
            {
                "dll": str(dll),
                "extensions": sorted(owned),
                "created": sorted(keys | new_keys),
            }
        )
        if state != original:
            operations.insert(0, (OWNER, original, state))
    completed = []
    try:
        for op in operations:
            reg.write(*op)
            completed.append(op)
    except Exception as error:
        failures = []
        for row, old, new in reversed(completed):
            try:
                reg.write(row, new, old)
            except (OSError, RuntimeError):
                failures.append(row[0])
        for key in sorted(new_keys, key=len, reverse=True):
            try:
                reg.remove_empty(key)
            except OSError:
                failures.append(key)
        if failures:
            raise RuntimeError(
                "登记失败且部分项无法还原。请检查 " + "、".join(failures)
            ) from error
        raise
    if remove:
        for key in sorted(keys, key=len, reverse=True):
            reg.remove_empty(key)
    return Changes(affected, skipped, len(operations))


def show(parent=None):
    """The only route to live HKCU writes is a button followed by explicit confirmation."""
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QImage, QPixmap
    from PySide6.QtWidgets import (
        QCheckBox,
        QDialog,
        QFileDialog,
        QGridLayout,
        QHBoxLayout,
        QLabel,
        QMessageBox,
        QPushButton,
        QVBoxLayout,
    )

    dialog = QDialog(parent)
    dialog.setWindowTitle("资源管理器缩略图")
    dialog.setMinimumWidth(540)
    layout = QVBoxLayout(dialog)
    intro = QLabel(
        "可先用本地文件测试。启用后，仅为当前用户补上缺少的缩略图处理程序。"
        "已有处理程序会保留，不更改默认打开方式。移动或删除应用前，请先撤销登记。"
    )
    intro.setWordWrap(True)
    layout.addWidget(intro)
    options = QGridLayout()
    checks = []
    for i, (title, extensions) in enumerate(GROUPS.items()):
        checkbox = QCheckBox(title)
        checkbox.setChecked(i == 0)
        checkbox.setToolTip("、".join(extensions))
        options.addWidget(checkbox, i // 2, i % 2)
        checks.append((checkbox, extensions))
    layout.addLayout(options)
    view = QLabel("使用独立测试程序生成预览，无需登记。")
    view.setAlignment(Qt.AlignCenter)
    view.setFixedHeight(196)
    view.setStyleSheet("background:#0f1419;border-radius:8px;color:#aebccb;")
    layout.addWidget(view)
    status = QLabel("系统可能继续使用已有缓存。可用新文件或刷新文件夹检查。")
    status.setWordWrap(True)
    layout.addWidget(status)

    def test():
        mask = "图片与文档 (" + " ".join("*." + ext for ext in sorted(EXTENSIONS)) + ")"
        path = QFileDialog.getOpenFileName(dialog, "测试文件", "", mask)[0]
        if not path:
            return
        try:
            w, h, pixels = preview(path, 184)
            img = QImage(pixels, w, h, 4 * w, QImage.Format_ARGB32_Premultiplied)
            view.setPixmap(QPixmap.fromImage(img))
            status.setText(f"扩展已返回 {w} × {h} 的缩略图。此测试没有改动系统设置。")
        except (OSError, ValueError, RuntimeError) as error:
            view.setText("预览失败")
            status.setText(str(error))

    def change(remove):
        if not getattr(sys, "frozen", False) or struct.calcsize("P") != 8:
            QMessageBox.warning(dialog, "缩略图", "请从完整的 64 位打包版操作。")
            return
        choices = [
            x for item, extensions in checks if item.isChecked() for x in extensions
        ]
        if not choices and not remove:
            status.setText("请先勾选至少一组格式。")
            return
        prompt = (
            "撤销此位置登记的所有缩略图格式？"
            if remove
            else "允许将缩略图扩展登记到当前用户并补齐以下缺失格式？\n"
            + "、".join(choices)
        )
        if (
            QMessageBox.question(
                dialog,
                "确认更改",
                prompt,
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            != QMessageBox.Yes
        ):
            return
        try:
            import ctypes

            changes = configure(_Registry(), DLL, choices, remove)
            if changes.writes:
                ctypes.windll.shell32.SHChangeNotify(0x08000000, 0, None, None)
            text = (
                f"变更 {len(changes.affected)} 个格式，更新 {changes.writes} 项登记。"
            )
            if changes.skipped:
                text += "已保留其他程序的登记 " + "、".join(changes.skipped)
            status.setText(text)
        except (OSError, ValueError, RuntimeError) as error:
            QMessageBox.warning(dialog, "操作未完成", str(error))

    buttons = QHBoxLayout()
    for title, callback in (
        ("测试缩略图", test),
        ("撤销全部登记", lambda: change(True)),
        ("启用或修复所选", lambda: change(False)),
        ("关闭", dialog.reject),
    ):
        btn = QPushButton(title)
        btn.setAutoDefault(False)
        btn.clicked.connect(callback)
        buttons.addWidget(btn)
    layout.addLayout(buttons)
    dialog.exec()

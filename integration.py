"""Optional per-user registration. Never overwrite an existing file choice."""

import ctypes
import json
import sys
from pathlib import Path

from PySide6.QtCore import QSettings, Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMessageBox,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)

import images
from widgets import button

APP_NAME = "千千看图"
ROOT = rf"Software\{APP_NAME}\OpenWith"
CAPS = ROOT + r"\Capabilities"
REGISTERED = r"Software\RegisteredApplications"
TYPES = {"Picture": sorted(images.FORMATS), "Document": ["pdf", "ofd", "ai"]}
FORMATS = frozenset(x for group in TYPES.values() for x in group)
VERBS = {"open": "用千千看图打开", "edit": "用千千看图编辑", "print": "用千千看图打印"}
CONFIG = (ROOT, "InstalledSelection")
WATCH = "associations/monitor"


def associations(exe, selected=None, verbs=()):
    exe = Path(exe)
    if exe.name.lower() != APP_NAME + ".exe" or not exe.is_absolute():
        raise ValueError("请从已打包的千千看图程序操作文件关联。")
    selected = set(FORMATS if selected is None else selected)
    verbs = set(verbs)
    if not selected or not selected <= FORMATS or not verbs <= VERBS.keys():
        raise ValueError("请选择支持的文件格式和菜单操作。")
    config = json.dumps(
        {"exe": str(exe), "formats": sorted(selected), "verbs": sorted(verbs)}
    )
    rows = [
        (*CONFIG, config),
        (CAPS, "ApplicationName", APP_NAME),
        (CAPS, "ApplicationDescription", "本地图片、PDF 和 OFD 查看器"),
        (CAPS, "ApplicationIcon", f'"{exe}",0'),
    ]
    for group, exts in TYPES.items():
        exts = sorted(selected.intersection(exts))
        if not exts:
            continue
        kind = "图片" if group == "Picture" else "文档"
        ident = APP_NAME + "." + kind
        key = "Software\\Classes\\" + ident
        rows.extend(
            [
                (key, "", APP_NAME + kind),
                (key + r"\DefaultIcon", "", f'"{exe}",0'),
                (key + r"\shell\open\command", "", f'"{exe}" "%1"'),
            ]
        )
        rows.extend((CAPS + r"\FileAssociations", "." + ext, ident) for ext in exts)
        for ext in exts:
            for verb in sorted(verbs):
                if group == "Document" and (
                    verb == "edit" or (verb == "print" and ext != "pdf")
                ):
                    continue
                slot = rf"Software\Classes\SystemFileAssociations\.{ext}\shell\{APP_NAME}.{verb}"
                rows.extend(
                    [
                        (slot, "", VERBS[verb]),
                        (slot, "Icon", f'"{exe}",0'),
                        (slot, "MultiSelectModel", "Single"),
                        (slot + r"\command", "", f'"{exe}" --from-shell {verb} "%1"'),
                    ]
                )
    return rows + [(REGISTERED, APP_NAME, CAPS)]


def _installed(value, exe):
    try:
        data = json.loads(value)
        if Path(data["exe"]) != Path(exe):
            raise ValueError
        selected, verbs = set(data["formats"]), set(data["verbs"])
        if not selected or not selected <= FORMATS or not verbs <= VERBS.keys():
            raise ValueError
        return selected, verbs
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError("登记来自其他安装位置或记录无效。请从原位置撤销。") from exc


def _read(key, name):
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key) as k:
            return winreg.QueryValueEx(k, name)
    except FileNotFoundError:
        return None


def _clean_verbs(winreg, keys):
    """An empty shell verb is still visible. Only remove empty, application-specific leaves."""
    if not hasattr(winreg, "QueryInfoKey"):
        return
    for key in sorted(keys, key=len, reverse=True):
        if f"\\shell\\{APP_NAME}." not in key:
            continue
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key) as k:
                if winreg.QueryInfoKey(k)[:2] != (0, 0):
                    continue
            winreg.DeleteKey(winreg.HKEY_CURRENT_USER, key)
        except FileNotFoundError:
            pass


def apply(exe, remove=False, selected=None, verbs=()):
    """Register candidate formats, not Windows' default program. Also handles v1.0 records."""
    import winreg

    def mapping(rows):
        return {(key, name): (value, winreg.REG_SZ) for key, name, value in rows}

    previous = _read(*CONFIG)
    if previous is not None:
        if previous[1] != winreg.REG_SZ:
            raise ValueError("原有登记记录类型不符，未作更改。")
        saved, commands = _installed(previous[0], exe)
        old = mapping(associations(exe, saved, commands))
    else:
        legacy = mapping(associations(exe))
        del legacy[CONFIG]
        existing = {row: value for row in legacy if (value := _read(*row)) is not None}
        if existing and existing != legacy:
            raise ValueError("检测到同名或不完整的旧版登记，未作更改。")
        old = existing
    requested = {} if remove else mapping(associations(exe, selected, verbs))
    changes = []
    for row in dict.fromkeys([*old, *requested]):
        current = _read(*row)
        if current is not None and current != old.get(row):
            raise ValueError("其他程序修改了同名项，请检查后重试。未作更改。")
        target = requested.get(row)
        if current != target:
            changes.append((row, current, target))

    def put(row, expected, target):
        key, name = row
        if _read(*row) != expected:
            raise RuntimeError("登记项已变动，无法继续。")
        with winreg.CreateKeyEx(
            winreg.HKEY_CURRENT_USER, key, 0, winreg.KEY_SET_VALUE
        ) as k:
            if target is None:
                winreg.DeleteValue(k, name)
            else:
                winreg.SetValueEx(k, name, 0, target[1], target[0])

    done = []
    try:
        for change in changes:
            put(*change)
            done.append(change)
        _clean_verbs(winreg, {row[0] for row, old, new in done if new is None})
    except (OSError, RuntimeError) as exc:
        failed = []
        for row, before, after in reversed(done):
            try:
                put(row, after, before)
            except (OSError, RuntimeError):
                failed.append(row[0])
        _clean_verbs(winreg, {row[0] for row, old, new in changes if old is None})
        if failed:
            raise RuntimeError(
                "部分登记项未能还原，请检查 " + "、".join(failed)
            ) from exc
        raise
    if changes:
        ctypes.windll.shell32.SHChangeNotify(0x08000000, 0, None, None)


def current_app(ext):
    if ext not in FORMATS:
        raise ValueError("未知的文件格式。")
    query = ctypes.windll.shlwapi.AssocQueryStringW
    query.argtypes = [
        ctypes.c_uint,
        ctypes.c_uint,
        ctypes.c_wchar_p,
        ctypes.c_wchar_p,
        ctypes.c_wchar_p,
        ctypes.POINTER(ctypes.c_uint),
    ]
    query.restype = ctypes.c_long

    def value(field):
        size = ctypes.c_uint(4096)
        text = ctypes.create_unicode_buffer(size.value)
        hr = query(0x400, field, "." + ext, None, text, ctypes.byref(size))
        if hr == 0:
            return text.value
        if (hr & 0xFFFFFFFF) in (0x80070483, 0x80070002):
            return ""
        return None

    # ASSOCSTR_PROGID identifies the association even when two displays names are identical.
    ident = value(20)
    title = value(4)
    if ident is None and title is None:
        return None
    return [ident or title or "", title or ident or "未设置"]


def _default_label(info):
    """Keep the OS identity for change detection, never show external names or ProgIDs."""
    if info is None:
        return "读取失败"
    ident = info[0].casefold()
    if not ident:
        return "未设置"
    if ident in (f"{APP_NAME}.图片", f"{APP_NAME}.文档", rf"applications\{APP_NAME}.exe"):
        return APP_NAME
    return "其他应用"


def _watch(settings):
    try:
        state = json.loads(settings.value(WATCH, "") or "{}")
        return {
            k: v
            for k, v in state.items()
            if k in FORMATS
            and isinstance(v, list)
            and len(v) == 2
            and all(isinstance(x, str) for x in v)
        }
    except (TypeError, ValueError, AttributeError):
        return {}


def set_monitor(settings, formats):
    keys = set(formats)
    if not keys:
        settings.remove(WATCH)
        return
    if not keys <= FORMATS:
        raise ValueError("不支持的格式。")
    state = {
        ext: info for ext in sorted(keys) if (info := current_app(ext)) is not None
    }
    if len(state) != len(keys):
        raise ValueError("部分格式的默认应用无法读取，未更新提醒。")
    settings.setValue(WATCH, json.dumps(state, ensure_ascii=False))


def check_changes(parent):
    """One read-only system comparison when the user has opted in. No background polling."""
    settings = getattr(parent, "settings", None)
    if settings is None:
        return []
    snapshot = _watch(settings)
    changes = []
    for ext, old in snapshot.items():
        try:
            new = current_app(ext)
        except OSError:
            continue
        if new is not None and new[0].casefold() != old[0].casefold():
            before, after = _default_label(old), _default_label(new)
            detail = f"{before} → {after}" if before != after else f"{after}（已变更）"
            changes.append(f".{ext}    {detail}")
            snapshot[ext] = new
    if changes:
        settings.setValue(WATCH, json.dumps(snapshot, ensure_ascii=False))
        summary = "\n".join(changes[:10])
        if len(changes) > 10:
            summary += f"\n另有 {len(changes) - 10} 项。"
        if (
            QMessageBox.question(
                parent,
                "默认应用已变化",
                summary + "\n\n是否打开 Windows 设置查看？",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            == QMessageBox.Yes
        ):
            QDesktopServices.openUrl(QUrl("ms-settings:defaultapps"))
    return changes


def show(parent):
    dlg = QDialog(parent)
    dlg.setWindowTitle("文件关联与资源管理器")
    dlg.resize(760, min(680, dlg.screen().availableGeometry().height() - 60))
    layout = QVBoxLayout(dlg)
    label = QLabel(
        "勾选要登记为千千看图候选的格式。仅作用于当前用户，默认打开程序由你在 Windows 设置中选择。"
        "移动程序前，请先从原位置撤销登记。"
    )
    label.setWordWrap(True)
    layout.addWidget(label)
    settings = getattr(parent, "settings", None)
    if settings is None:
        settings = QSettings()
    snapshot = _watch(settings)
    selected, commands = set(snapshot) or set(FORMATS), set()
    try:
        previous = _read(*CONFIG)
        if previous:
            selected, commands = _installed(previous[0], sys.executable)
    except (OSError, ValueError, ImportError) as exc:
        label.setText(str(exc))
    rows = sorted(FORMATS)
    table = QTableWidget(len(rows), 3)
    table.setHorizontalHeaderLabels(["格式", "类别", "当前默认应用"])
    table.horizontalHeader().setSectionResizeMode(2, QHeaderView.Stretch)
    table.verticalHeader().hide()
    table.setEditTriggers(QAbstractItemView.NoEditTriggers)
    table.setSelectionBehavior(QAbstractItemView.SelectRows)
    table.setAlternatingRowColors(True)
    table.setShowGrid(False)
    stats = QLabel()

    def checked():
        return {
            ext
            for i, ext in enumerate(rows)
            if table.item(i, 0).checkState() == Qt.Checked
        }

    def count():
        stats.setText(f"已选 {len(checked())} / {len(rows)}")

    def select(keys):
        table.blockSignals(True)
        for i, ext in enumerate(rows):
            table.item(i, 0).setCheckState(Qt.Checked if ext in keys else Qt.Unchecked)
        table.blockSignals(False)
        count()

    def update_names():
        for i, ext in enumerate(rows):
            try:
                value = current_app(ext)
            except OSError:
                value = None
            name = QTableWidgetItem(_default_label(value))
            name.setToolTip("可在 Windows 默认应用中查看详情或更改设置。")
            table.setItem(i, 2, name)

    for i, ext in enumerate(rows):
        item = QTableWidgetItem("." + ext)
        item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
        table.setItem(i, 0, item)
        group = (
            "文档"
            if ext in TYPES["Document"]
            else "相机 RAW"
            if ext in images.RAW
            else "图片"
        )
        table.setItem(i, 1, QTableWidgetItem(group))
    select(selected)
    update_names()
    table.itemChanged.connect(count)
    tools = QHBoxLayout()
    for title, keys in (
        ("全部", FORMATS),
        (
            "常用图片",
            {"jpg", "jpeg", "png", "webp", "bmp", "gif", "tif", "tiff", "heic", "avif"},
        ),
        ("RAW", images.RAW),
        ("文档", TYPES["Document"]),
        ("清空", set()),
    ):
        tools.addWidget(button(title, lambda subset=keys: select(subset)))
    tools.addStretch()
    tools.addWidget(stats)
    tools.addWidget(button("刷新列表", update_names))
    layout.addLayout(tools)
    layout.addWidget(table, 1)
    verbs = {}
    actions = QHBoxLayout()
    actions.addWidget(QLabel("右键菜单"))
    for command, text in VERBS.items():
        box = QCheckBox(text)
        box.setChecked(command in commands)
        verbs[command] = box
        actions.addWidget(box)
    actions.addStretch()
    layout.addLayout(actions)
    note = QLabel(
        "图片支持打开、编辑和打印。PDF 支持打开与打印。AI、OFD 仅打开。"
        "Windows 11 可能将菜单放在“显示更多选项”下。"
    )
    note.setWordWrap(True)
    layout.addWidget(note)
    monitor = QCheckBox("启动时检查所选格式的默认应用变化并提醒")
    monitor.setChecked(bool(snapshot))

    def save_monitor():
        try:
            if monitor.isChecked() and not checked():
                raise ValueError("请先选择要检查的格式。")
            set_monitor(settings, checked() if monitor.isChecked() else set())
            QMessageBox.information(
                dlg, "提醒设置", "已保存提醒选项。只在启动时比较，不会自动改回。"
            )
        except (ValueError, OSError) as exc:
            QMessageBox.warning(dlg, "提醒设置", str(exc))

    watch = QHBoxLayout()
    watch.addWidget(monitor)
    watch.addStretch()
    watch.addWidget(button("保存提醒选项", save_monitor))
    layout.addLayout(watch)

    def change(remove=False):
        try:
            if not getattr(sys, "frozen", False):
                raise ValueError("请从已打包的千千看图程序操作文件关联。")
            selected = checked()
            choices = [verb for verb, box in verbs.items() if box.isChecked()]
            if not remove and not selected:
                raise ValueError("请至少选择一种要登记的格式。")
            prompt = (
                "撤销此安装位置的全部候选格式与右键菜单？提醒选项单独管理。"
                if remove
                else f"将当前用户的千千看图候选格式更新为所选 {len(selected)} 项，并同步右键菜单？"
                "此前登记但本次未勾选的千千看图项目会被移除。"
            )
            if (
                QMessageBox.question(
                    dlg,
                    "确认更改",
                    prompt,
                    QMessageBox.Yes | QMessageBox.No,
                    QMessageBox.No,
                )
                != QMessageBox.Yes
            ):
                return
            apply(sys.executable, remove, selected, choices)
        except (OSError, ValueError, RuntimeError) as exc:
            QMessageBox.warning(dlg, "未完成登记", str(exc))
            return
        if not remove:
            QDesktopServices.openUrl(
                QUrl("ms-settings:defaultapps?registeredAppUser=" + APP_NAME)
            )
        else:
            QMessageBox.information(dlg, "文件关联", "已撤销此位置的千千看图登记。")
        dlg.accept()

    footer = QHBoxLayout()
    footer.addWidget(button("登记所选并打开系统设置", change, primary=True))
    footer.addWidget(button("撤销全部登记", lambda: change(True)))
    footer.addWidget(
        button(
            "只打开 Windows 默认应用",
            lambda: QDesktopServices.openUrl(QUrl("ms-settings:defaultapps")),
        )
    )
    close = QDialogButtonBox(QDialogButtonBox.Close)
    close.rejected.connect(dlg.reject)
    footer.addStretch()
    footer.addWidget(close)
    layout.addLayout(footer)
    dlg.exec()
    dlg.deleteLater()

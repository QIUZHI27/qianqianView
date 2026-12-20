"""Portable viewer settings and side-by-side, local package updates."""

import hashlib
import json
import os
from pathlib import Path, PureWindowsPath
import re
from tempfile import TemporaryDirectory
from zipfile import ZipFile
from PySide6.QtWidgets import QFileDialog, QMessageBox

VERSION = "1.4"
PRODUCT = "千千看图"
PROFILE = PRODUCT + ".1"
# Keep the earlier identifiers only for input compatibility and scratch-file guards.
EARLIER_PRODUCTS = ("LumaView", "qianqianView")
LEGACY_PROFILE = EARLIER_PRODUCTS[0] + ".1"
PREVIOUS_PROFILE = EARLIER_PRODUCTS[1] + ".1"
BATCH_PREFIX = PRODUCT + "-批量-"
OFD_PREFIX = PRODUCT + "-文档-"
SCRATCH_PREFIXES = (
    BATCH_PREFIX, OFD_PREFIX,
    EARLIER_PRODUCTS[1].casefold() + "-batch-", EARLIER_PRODUCTS[1].casefold() + "-ofd-",
)
THEMES = ("", "#192739", "#142c2a", "#181819")


def color(value):
    return value if isinstance(value, str) and re.fullmatch("#[0-9a-fA-F]{6}", value) else ""


def export_data(parent, name):
    values = dict(parent.config)
    for key in ("global", "music", "pinned", "capture_key", "online_check"):
        values.pop(key, None)
    data = {
        "format": PROFILE,
        "options": values,
        "favorites": parent.favorites,
        "recent": parent.recent if values["recent"] else [],
        "tint": parent.tint,
    }
    encoded = json.dumps(data, ensure_ascii=False, indent=2).encode("utf8")
    _parse(encoded, parent.config)
    with open(name, "xb") as f:
        f.write(encoded)


def parse_data(name, config):
    if Path(name).stat().st_size > 4 * 1024**2:
        raise ValueError("资料文件过大。")
    return _parse(Path(name).read_bytes(), config)


def _parse(raw, config):
    from integration import FORMATS

    if len(raw) > 4 * 1024**2:
        raise ValueError("资料文件超过 4 MiB。")
    doc = json.loads(raw.decode("utf-8-sig"))
    if not isinstance(doc, dict) or doc.get("format") not in (PROFILE, LEGACY_PROFILE, PREVIOUS_PROFILE):
        raise ValueError("请选择千千看图导出的资料文件，也可导入兼容的旧版资料。")
    opts = dict(config)
    if doc["format"] == LEGACY_PROFILE and "classic" in opts:
        # In 1.1 the skin selection always referred to the dark palettes.
        opts["classic"] = False
    maxima = dict(
        wheel=3,
        double=1,
        end=3,
        order=2,
        effect=6,
        background=3,
        skin=3,
        capture_key=25,
        interval=120,
    )
    for k, v in doc["options"].items():
        if k == "capture_key":
            continue
        if k not in opts or k in ("global", "music", "pinned", "online_check") or type(v) != type(opts[k]):
            raise ValueError("资料含未知或不允许的设置。")
        if k in maxima and not int(k == "interval") <= v <= maxima[k]:
            raise ValueError("设置超出取值范围。")
        opts[k] = v

    def items(key):
        source = doc[key]
        if not isinstance(source, list) or len(source) > 10000:
            raise ValueError("资料列表无效。")
        paths = []
        for value in source:
            if not isinstance(value, str) or "\0" in value or len(value) > 32000:
                raise ValueError("资料中的路径无效。")
            p = PureWindowsPath(value)
            if not p.is_absolute() or len(p.drive) != 2 or p.suffix[1:].lower() not in FORMATS:
                raise ValueError(f"资料仅支持本地盘符下的图片和文档。未导入或导出。\n{value[:160]}")
            paths.append(value)
        return list(dict.fromkeys(paths))

    tint = doc.get("tint", "")
    if tint and not color(tint):
        raise ValueError("主题颜色无效。")
    return opts, items("favorites"), items("recent")[:15], tint


def transfer(parent, writing):
    try:
        if writing:
            name, _ = QFileDialog.getSaveFileName(
                parent, "导出偏好和路径记录", "千千看图资料.json", "千千看图资料 (*.json)"
            )
            if name:
                export_data(parent, name)
                parent.statusBar().showMessage("资料已导出，内含本机文件路径。", 5000)
            return
        name, _ = QFileDialog.getOpenFileName(parent, "导入千千看图资料", "", "千千看图资料 (*.json)")
        if not name:
            return
        opts, favorites, recent, tint = parse_data(name, parent.config)
        merged = list(dict.fromkeys(parent.favorites + favorites))
        records = list(dict.fromkeys(recent + parent.recent))[:15] if opts["recent"] else []
        snapshot = dict(
            format=PROFILE,
            options={
                k: v
                for k, v in opts.items()
                if k not in ("global", "pinned", "music", "capture_key")
            },
            favorites=merged,
            recent=records,
            tint=tint,
        )
        _parse(json.dumps(snapshot, ensure_ascii=False, indent=2).encode("utf8"), opts)
        if (
            QMessageBox.question(
                parent,
                "导入千千看图资料",
                f"应用文件中的偏好与主题，并合并 {len(favorites)} 个收藏和 {len(recent)} 条最近记录？\n"
                "关闭最近记录的设置会清空列表。全局热键、音乐路径、系统登记和置顶状态保持原值。",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            != QMessageBox.Yes
        ):
            return
        parent.config = opts
        parent.tint = tint
        parent.settings.setValue("customTint", tint)
        parent.favorites = merged
        parent.recent = records
        for k, v in opts.items():
            parent.settings.setValue("options/" + k, v)
        parent.settings.setValue("favorites", parent.favorites)
        parent.settings.setValue("recent", parent.recent)
        parent.update_recent()
        parent.apply_config()
        parent.sync()
        parent.statusBar().showMessage("已合并资料。新解码选项从下次打开图片起生效。", 6500)
    except Exception as exc:
        QMessageBox.warning(parent, "资料操作失败", str(exc))


def validate(archive):
    members = archive.infolist()
    if not 3 <= len(members) <= 6000 or sum(i.file_size for i in members) > 1024**3:
        raise ValueError("升级包大小或数量异常。")
    if any(all(i.filename.startswith(old + "/") for i in members) for old in EARLIER_PRODUCTS):
        raise ValueError("这是旧版运行包。请选择千千看图的新版 ZIP。若要迁移设置，请先从旧版导出资料，再从设置菜单导入 JSON。")
    seen = set()
    for i in members:
        path = PureWindowsPath(i.filename)
        if (
            i.is_dir()
            or not i.filename.startswith(PRODUCT + "/")
            or "\\" in i.filename
            or not 2 <= len(path.parts) < 24
            or i.filename != path.as_posix()
            or any(
                v in ("..", ".")
                or v.endswith((".", " "))
                or ":" in v
                or PureWindowsPath(v).is_reserved()
                for v in path.parts
            )
            or (i.external_attr >> 16) & 0o170000 == 0o120000
            or i.filename.casefold() in seen
        ):
            raise ValueError("安装包包含非法路径、链接或重复文件。")
        seen.add(i.filename.casefold())
    key = PRODUCT + "/release.json"
    if key not in archive.namelist():
        raise ValueError("未找到千千看图升级清单。")
    if archive.getinfo(key).file_size > 2 * 1024**2:
        raise ValueError("清单大小异常。")
    doc = json.loads(archive.read(key))
    if not isinstance(doc, dict) or not isinstance(doc.get("sha256"), dict):
        raise ValueError("千千看图升级清单格式无效。")
    version = doc.get("version")
    if (
        doc.get("product") != PRODUCT
        or not isinstance(version, str)
        or not re.fullmatch(r"\d{1,4}\.\d{1,4}(?:\.\d{1,4})?", version)
    ):
        raise ValueError("未识别的产品或版本。")
    names = set(archive.namelist()) - {key}
    if (
        names != set(doc["sha256"])
        or not {f"{PRODUCT}/{PRODUCT}.exe", f"{PRODUCT}/_internal/使用说明.md"} <= names
    ):
        raise ValueError("文件清单不完整。")
    return doc


def install(archive, base):
    doc = validate(archive)
    dest = Path(base) / (PRODUCT + "-" + doc["version"])
    if dest.exists():
        raise FileExistsError(f"目标已存在，请选择其他位置。\n{dest}")
    with TemporaryDirectory(dir=base, prefix="." + PRODUCT + "-") as tmp:
        for name, expected in doc["sha256"].items():
            p = Path(tmp) / name
            p.parent.mkdir(parents=True, exist_ok=True)
            digest = hashlib.sha256()
            with archive.open(name) as source, p.open("xb") as output:
                while chunk := source.read(1 << 20):
                    digest.update(chunk)
                    output.write(chunk)
            if digest.hexdigest() != expected:
                raise ValueError(f"文件与清单不符。\n{name}")
        root = Path(tmp) / PRODUCT
        (root / "release.json").write_bytes(archive.read(PRODUCT + "/release.json"))
        os.rename(root, dest)
    return dest


def update(parent):
    name, _ = QFileDialog.getOpenFileName(parent, "检查本地千千看图运行包", "", "千千看图运行包 (*.zip)")
    if not name:
        return
    try:
        with ZipFile(name) as archive:
            version = validate(archive)["version"]
            if tuple(map(int, version.split("."))) <= tuple(map(int, VERSION.split("."))):
                QMessageBox.information(
                    parent, "版本检查", f"当前 {VERSION}，所选包 {version}，无需升级。"
                )
                return
            if (
                QMessageBox.question(
                    parent,
                    "本地升级",
                    f"当前 {VERSION}，可用 {version}。是否校验文件并解压到新目录？\n"
                    "仅使用可信来源的包。清单只能检查文件完整性，无法验证发布者身份。\n"
                    "旧程序会保留，新程序需自行启动。",
                    QMessageBox.Yes | QMessageBox.No,
                    QMessageBox.No,
                )
                != QMessageBox.Yes
            ):
                return
            folder = QFileDialog.getExistingDirectory(parent, "选择新版本的存放位置")
            if folder:
                path = install(archive, folder)
                QMessageBox.information(parent, "新版本已解压", str(path))
    except Exception as exc:
        QMessageBox.warning(parent, "无法升级", str(exc))

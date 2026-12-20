"""Self-contained, editable 千千看图 designs. Project parts are never extracted."""
from __future__ import annotations

from dataclasses import dataclass, asdict, replace
import json
import math
import os
from pathlib import Path
import re
import tempfile
from zipfile import ZipFile, ZIP_DEFLATED, ZIP_STORED
from io import BytesIO

from PIL import Image
from PySide6.QtCore import Qt, QRectF, QPointF, QByteArray, QBuffer, QIODevice
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QImage, QLinearGradient, QBrush
import images

PROJECT = "千千看图设计"
PROJECT_TYPES = images.DESIGN_TYPES
MAX_PIXELS = 64_000_000
MAX_ASSETS = 72_000_000
MAX_LAYERS = 100
MIB = 1024 ** 2
KINDS = {"text": "文字", "image": "图片", "rect": "矩形", "oval": "圆形",
         "star": "星芒", "arch": "拱形", "wave": "波浪", "ring": "圆环", "slope": "山峦"}
FONTS = ("Microsoft YaHei UI", "SimSun", "Arial", "Georgia")
DEFAULT_FONT, SERIF, SANS, LATIN_SERIF = FONTS


@dataclass
class Layer:
    kind: str
    x: int
    y: int
    w: int
    h: int
    color: str = "#1e3031"
    text: str = ""
    font: str = DEFAULT_FONT
    size: int = 72
    bold: bool = False
    align: int = 0
    angle: int = 0
    opacity: int = 100
    asset: str = ""
    fit: int = 0
    radius: int = 0
    visible: bool = True
    locked: bool = False
    shift_x: int = 0
    shift_y: int = 0
    zoom: int = 100
    artwork: str = "mountains"

    @property
    def title(self):
        return (self.text.split("\n")[0].strip() or KINDS[self.kind])[:28]

    def bounds(self):
        return QRectF(self.x, self.y, self.w, self.h)


@dataclass
class Project:
    title: str
    width: int
    height: int
    background: str
    layers: list[Layer]

    def clone(self):
        return replace(self, layers=[replace(layer) for layer in self.layers])

    def assets(self):
        return {layer.asset for layer in self.layers if layer.kind == "image" and layer.asset}


def _number(n, lower, upper):
    if type(n) is not int or not lower <= n <= upper:
        raise ValueError(f"数值应在 {lower} 到 {upper} 之间。")


def _color(value):
    if not isinstance(value, str) or not re.fullmatch("#[0-9a-fA-F]{6}", value):
        raise ValueError("颜色应使用六位 RGB 十六进制表示。")


def output_size(document, scale=1):
    _number(scale, 1, 4)
    _number(document.width, 16, 16000)
    _number(document.height, 16, 16000)
    width, height = document.width * scale, document.height * scale
    if width * height > MAX_PIXELS or max(width, height) > 24000:
        raise ValueError("输出超过 6400 万像素或单边超过 24000 像素，请减小倍率或画布尺寸。")
    return width, height


def _validate(d):
    output_size(d)
    _color(d.background)
    if not isinstance(d.title, str) or len(d.title) > 128 or not isinstance(d.layers, list):
        raise ValueError("工程标题或图层列表无效。")
    _number(len(d.layers), 0, MAX_LAYERS)
    for a in d.layers:
        if not isinstance(a, Layer) or not isinstance(a.kind, str) or a.kind not in KINDS:
            raise ValueError("图层类型无效。")
        for key in ("x", "y"):
            _number(getattr(a, key), -32000, 32000)
        for key in ("w", "h"):
            _number(getattr(a, key), 1, 32000)
        _number(a.size, 1, 2000)
        _number(a.angle, -180, 180)
        _number(a.opacity, 0, 100)
        _number(a.radius, 0, 16000)
        _number(a.align, 0, 2)
        _number(a.fit, 0, 2)
        _number(a.zoom, 100, 400)
        _number(a.shift_x, -100, 100)
        _number(a.shift_y, -100, 100)
        if any(type(x) is not bool for x in (a.bold, a.visible, a.locked)):
            raise ValueError("图层状态无效。")
        _color(a.color)
        if not isinstance(a.text, str) or len(a.text) > 4000 or not isinstance(a.font, str) or len(a.font) > 128:
            raise ValueError("文字过长或字体无效。")
        if not isinstance(a.asset, str) or not re.fullmatch(r"[a-z0-9_-]{0,48}", a.asset):
            raise ValueError("素材编号无效。")
        if a.artwork not in ("mountains", "dusk", "dawn", "blossom", "studio"):
            raise ValueError("未知的内置插画。")


def _png(qimage):
    data = QByteArray()
    buf = QBuffer(data)
    buf.open(QIODevice.OpenModeFlag.WriteOnly)
    if not qimage.save(buf, "PNG"):
        raise ValueError("无法写入素材。")
    buf.close()
    return bytes(data)


def save_project(path, document, assets, overwrite=False):
    """Commit only after completing the ZIP, preserving the existing file on failure."""
    _validate(document)
    target = Path(path)
    project_type = images.suffix(target)
    if project_type not in PROJECT_TYPES:
        raise ValueError(f"项目文件应以 .{PROJECT} 结尾。")
    if not overwrite and target.exists():
        raise FileExistsError(target)
    keys = sorted(document.assets())
    if any(k not in assets or assets[k].isNull() for k in keys):
        raise ValueError("工程缺少图片素材。")
    if sum(assets[k].width() * assets[k].height() for k in keys) > MAX_ASSETS:
        raise ValueError("当前工程的素材合计超过 7200 万像素。")
    temp = tempfile.NamedTemporaryFile(dir=target.parent, prefix=".千千看图-设计-", delete=False)
    try:
        with temp, ZipFile(temp, "w", ZIP_STORED) as arc:
            # In-place edits of a legacy project must still reopen in that version.
            payload = {"format": project_type, "version": 1, "document": asdict(document)}
            data = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
            if len(data) > 2 * MIB:
                raise ValueError("工程文字过多。")
            arc.writestr("document.json", data, compress_type=ZIP_DEFLATED)
            for key in keys:
                arc.writestr(f"media/{key}.png", _png(assets[key]))
        if os.path.getsize(temp.name) > 320 * MIB:
            raise ValueError("工程文件超过 320 MiB。")
        if overwrite:
            os.replace(temp.name, target)
        elif os.name == "nt":
            os.rename(temp.name, target)
        else:
            os.link(temp.name, target)
    finally:
        Path(temp.name).unlink(missing_ok=True)


def load_project(path):
    """Read only explicitly listed, bounded PNG resources, without loading external paths."""
    if Path(path).stat().st_size > 320 * MIB:
        raise ValueError("工程文件超过 320 MiB。")
    with ZipFile(path) as arc:
        parts = arc.infolist()
        names = {info.filename for info in parts}
        if (len(parts) != len(names) or len(parts) > MAX_LAYERS + 1 or "document.json" not in names
                or sum(info.file_size for info in parts) > 320 * MIB or
                any(info.flag_bits & 1 or info.compress_type not in (ZIP_STORED, ZIP_DEFLATED) for info in parts)
                or arc.getinfo("document.json").file_size > 2 * MIB):
            raise ValueError("工程数据无效或超出大小限制。")
        try:
            payload = json.loads(arc.read("document.json"))
            if payload["format"] not in PROJECT_TYPES or payload["version"] != 1:
                raise ValueError("不支持的工程版本。")
            info = payload["document"]
            doc = Project(**info)
            if not isinstance(doc.layers, list) or len(doc.layers) > MAX_LAYERS:
                raise ValueError("图层数量无效。")
            doc.layers = [Layer(**obj) for obj in doc.layers]
            _validate(doc)
        except (TypeError, KeyError, RecursionError, json.JSONDecodeError) as exc:
            raise ValueError("无法识别工程格式。") from exc
        if names != {"document.json"} | {f"media/{key}.png" for key in doc.assets()}:
            raise ValueError("工程素材清单不一致。")
        assets, pixels = {}, 0
        for key in sorted(doc.assets()):
            with Image.open(BytesIO(arc.read(f"media/{key}.png")), formats=("PNG",)) as pic:
                pixels += pic.width * pic.height
                if pixels > MAX_ASSETS or max(pic.size) > 64000:
                    raise ValueError("工程内的素材像素超过限制。")
                assets[key] = images.qimage(pic)
    return doc, assets


def _shape(kind, w, h, radius):
    outline = QPainterPath()
    bounds = QRectF(0, 0, w, h)
    if kind in ("oval", "ring"):
        outline.addEllipse(bounds)
        if kind == "ring":
            edge = min(w, h) * 0.055
            outline.addEllipse(bounds.adjusted(edge, edge, -edge, -edge))
    elif kind == "arch":
        rise = min(h, w/2)
        outline.moveTo(0, h)
        outline.lineTo(0, rise)
        outline.cubicTo(0, -.33*rise, w, -.33*rise, w, rise)
        outline.lineTo(w, h)
        outline.closeSubpath()
    elif kind == "star":
        for i in range(24):
            r, a = (0.31 if i % 2 else 0.5), i * math.pi / 12
            point = QPointF(w*(0.5+r*math.cos(a)), h*(0.5+r*math.sin(a)))
            outline.moveTo(point) if i == 0 else outline.lineTo(point)
        outline.closeSubpath()
    elif kind == "wave":
        outline.moveTo(0, h*.38)
        outline.cubicTo(w*.36, h*.94, w*.67, -h*.45, w, h*.24)
        outline.lineTo(w, h)
        outline.lineTo(0, h)
        outline.closeSubpath()
    elif kind == "slope":
        outline.moveTo(0, h*.48)
        for x, y in ((.18,.28),(.29,.38),(.52,.03),(.65,.27),(.7,.22),(.83,.4),(1,.27),(1,1),(0,1)):
            outline.lineTo(x*w, y*h)
        outline.closeSubpath()
    else:
        outline.addRoundedRect(bounds, min(radius, w/2, h/2), min(radius, w/2, h/2))
    return outline


def _landscape(p, width, height):
    """Original scalable artwork for empty photo slots, replaced on import."""
    sky = QLinearGradient(0, 0, 0, height)
    sky.setColorAt(0, QColor("#88b7bb"))
    sky.setColorAt(.63, QColor("#efd5ae"))
    sky.setColorAt(1, QColor("#e6a476"))
    p.fillRect(QRectF(0, 0, width, height), QBrush(sky))
    r = min(width, height)*.144
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor("#fff5c8"))
    p.drawEllipse(QPointF(width*.65, height*.37), r, r)
    for top, offset, kind, color in ((.31, .08, "slope", "#739692"), (.46, -.24, "slope", "#365f63"),
                                      (.59, 0, "wave", "#205155"), (.71, -.25, "wave", "#16383e")):
        p.save()
        p.translate((offset - .18)*width, top*height)
        p.fillPath(_shape(kind, 1.55*width, (1-top)*height, 0), QColor(color))
        p.restore()


def _illustration(p, layer):
    """A replaceable original illustration at each template's aspect ratio."""
    w, h, scene = layer.w, layer.h, layer.artwork
    if scene == "mountains":
        _landscape(p, w, h)
        return
    p.setPen(Qt.PenStyle.NoPen)
    p.scale(w/100, h/100)
    if scene == "blossom":
        p.fillRect(QRectF(0, 0, 100, 100), QColor("#f7cfa9"))
        p.setBrush(QColor("#526b50"))
        p.drawEllipse(QRectF(17, 68, 38, 32))
        p.drawEllipse(QRectF(60, 57, 35, 25))
        p.fillRect(QRectF(52, 55, 4, 45), QColor("#526b50"))
        p.translate(53, 44)
        for i in range(8):
            p.rotate(45)
            p.setBrush(QColor("#9f3c40" if i % 2 else "#ce5e56"))
            p.drawEllipse(QRectF(-11, -39, 22, 33))
        p.setBrush(QColor("#ffc951"))
        p.drawEllipse(QRectF(-12, -12, 24, 24))
    elif scene == "studio":
        p.fillRect(QRectF(0, 0, 100, 100), QColor("#d98753"))
        p.setBrush(QColor("#ffd08b"))
        p.drawEllipse(QRectF(20, 17, 80, 49.5))
        p.fillRect(QRectF(0, 66, 100, 34), QColor("#eeb98c"))
        p.setBrush(QColor("#b86543"))
        p.drawEllipse(QRectF(41, 68, 78, 10))
        p.setBrush(QColor("#72432f"))
        p.drawRoundedRect(QRectF(50, 27, 16, 11), 1, 1)
        p.setBrush(QColor("#f7e9d7"))
        p.drawRoundedRect(QRectF(38, 37, 40, 38), 6, 4)
        p.fillRect(QRectF(38, 48, 40, 16), QColor("#fbf6e9"))
        p.setBrush(QColor("#af4523"))
        p.drawEllipse(QRectF(52, 52, 12, 7.42))
        p.setBrush(QColor("#e75829"))
        p.drawEllipse(QRectF(23, 64, 24, 15))
    else:
        night = scene == "dusk"
        sky = QLinearGradient(0, 0, 0, 100)
        sky.setColorAt(0, QColor("#163346" if night else "#f6c086"))
        sky.setColorAt(.66, QColor("#966785" if night else "#f2a57b"))
        sky.setColorAt(1, QColor("#f1b375"))
        p.fillRect(QRectF(0, 0, 100, 100), QBrush(sky))
        p.setBrush(QColor("#ffe8b2"))
        p.drawEllipse(QPointF(64, 30), 15, 15*w/h)
        if night:
            for x, y in ((13, 24), (22, 43), (24, 17), (45, 38), (77, 7), (88, 26), (85, 41)):
                p.drawEllipse(QPointF(x, y), .4, .4)
        for i, roof in enumerate((58, 45, 61, 54, 63, 51, 71, 63, 55, 42, 63, 66, 44)):
            p.fillRect(QRectF(i*8, roof, 8.1, 100-roof), QColor("#37546a" if night else "#b96054"))
        for i, roof in enumerate((76, 63, 78, 55, 85, 69, 73, 66)):
            p.fillRect(QRectF(i*13, roof, 13.1, 100-roof), QColor("#102c3e" if night else "#374457"))
            for row in range(roof+4, 99, 5):
                for column in range(3):
                    if (row+i*column) % 3:
                        p.fillRect(QRectF(i*13+2+column*3.5, row, 1.6, 1.8), QColor("#f5cf89"))


def _draw_layer(p, a, assets):
    p.save()
    try:
        p.translate(a.x+a.w/2, a.y+a.h/2)
        p.rotate(a.angle)
        p.translate(-a.w/2, -a.h/2)
        p.setOpacity(a.opacity / 100)
        box = QRectF(0, 0, a.w, a.h)
        if a.kind == "text":
            font = QFont(a.font)
            font.setBold(a.bold)
            font.setPixelSize(a.size)
            p.setFont(font)
            p.setPen(QColor(a.color))
            flags = (Qt.AlignmentFlag.AlignLeft, Qt.AlignmentFlag.AlignHCenter,
                     Qt.AlignmentFlag.AlignRight)[a.align] | Qt.AlignmentFlag.AlignVCenter
            p.setClipRect(box, Qt.ClipOperation.IntersectClip)
            p.drawText(box, int(flags) | int(Qt.TextFlag.TextWrapAnywhere), a.text)
        elif a.kind == "image":
            path = _shape("rect", a.w, a.h, a.radius)
            p.setClipPath(path, Qt.ClipOperation.IntersectClip)
            image = assets.get(a.asset)
            if image is None:
                _illustration(p, a)
            elif a.fit == 2:
                p.drawImage(box, image)
            else:
                factor = (max if a.fit == 0 else min)(a.w/image.width(), a.h/image.height()) * a.zoom/100
                w, h = image.width()*factor, image.height()*factor
                offset_x = (a.w - w) * (100 + a.shift_x) / 200
                offset_y = (a.h - h) * (100 + a.shift_y) / 200
                p.drawImage(QRectF(offset_x, offset_y, w, h), image)
        else:
            p.fillPath(_shape(a.kind, a.w, a.h, a.radius), QColor(a.color))
    finally:
        p.restore()


def draw_project(p, document, assets, target):
    p.save()
    try:
        p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.TextAntialiasing |
                         QPainter.RenderHint.SmoothPixmapTransform)
        p.setClipRect(target, Qt.ClipOperation.IntersectClip)
        p.fillRect(target, QColor(document.background))
        p.translate(target.topLeft())
        p.scale(target.width()/document.width, target.height()/document.height)
        for layer in document.layers:
            if layer.visible:
                _draw_layer(p, layer, assets)
    finally:
        p.restore()


def render(document, assets, scale=1, *, thumbnail=None):
    _validate(document)
    w, h = output_size(document, scale)
    if thumbnail:
        factor = min(thumbnail / w, thumbnail / h)
        w, h = max(1, round(w*factor)), max(1, round(h*factor))
    bitmap = QImage(w, h, QImage.Format.Format_RGBA8888)
    if bitmap.isNull():
        raise MemoryError("无法创建画布，请尝试较小的尺寸。")
    painter = QPainter(bitmap)
    try:
        draw_project(painter, document, assets, QRectF(0, 0, w, h))
    finally:
        painter.end()
    return bitmap


def export(path, document, assets, scale=1, overwrite=False):
    ext = images.suffix(path)
    if ext not in ("jpg", "jpeg", "png", "webp"):
        raise ValueError("可导出 PNG、JPEG 或 WebP 图片。")
    picture = images.pillow(render(document, assets, scale))
    images.write_checked(path, images.encode(picture, ext, 96), replace=overwrite)


def _t(text, x, y, w, h, size, color, *, font=DEFAULT_FONT, bold=False, align=0, **kwargs):
    return Layer("text", x, y, w, h, color, text, font, size, bold, align, **kwargs)


def _pic(x, y, w, h, radius=0, **kwargs):
    return Layer("image", x, y, w, h, radius=radius, **kwargs)


def templates():
    """Templates contain normal, editable primitives only."""
    return [
        Project("山海手记", 1200, 1500, "#faf4e6", [
            _t("W A N D E R     /     0 1", 68, 41, 670, 60, 27, "#224844", font=SANS, bold=True),
            _t("旅行图志", 830, 41, 294, 60, 31, "#224844", align=2),
            _pic(68, 126, 1064, 949),
            Layer("oval", 972, 995, 121, 121, "#f06d48"),
            _t("01", 970, 993, 125, 122, 48, "#fff8e8", font=LATIN_SERIF, align=1),
            _t("去山里，听风。", 61, 1097, 1092, 197, 136, "#173d3b", font=SERIF, bold=True),
            Layer("rect", 73, 1323, 1054, 3, "#234a48"),
            _t("沿着山脊走，直到海面亮起来", 73, 1341, 935, 80, 39, "#385652"),
            _t("07   /   17", 877, 1341, 250, 80, 33, "#385652", font=SANS, align=2),
        ]),
        Project("新展预告", 1080, 1440, "#ede8df", [
            Layer("rect", 0, 0, 1080, 14, "#292929"),
            _t("STUDIO   28", 66, 44, 500, 61, 35, "#222222", font=SANS, bold=True),
            _t("年度设计展", 674, 44, 340, 61, 33, "#222222", align=2),
            Layer("oval", 181, 249, 766, 766, "#f54e27"),
            Layer("arch", 58, 386, 440, 690, "#1638a0"),
            Layer("ring", 434, 80, 575, 575, "#eeac24"),
            Layer("star", 603, 688, 344, 344, "#171717", angle=-9),
            _t("形  与  色", 54, 1112, 670, 160, 123, "#131313", bold=True),
            _t("FORM  /  COLOR", 66, 1282, 641, 79, 41, "#131313", font=SANS, bold=True),
            _t("10.24 — 11.02\n东岸艺术馆", 620, 1155, 394, 170, 46, "#131313", align=2),
        ]),
        Project("夜航特辑", 1920, 1080, "#112b30", [
            _pic(958, 0, 962, 1080, artwork="dusk"),
            Layer("ring", 920, -213, 743, 743, "#e9bf70", opacity=68),
            _t("P O D C A S T      •      1 6", 108, 99, 730, 80, 38, "#def3ed", font=SANS),
            _t("夜航电台", 91, 321, 850, 224, 166, "#e7f1df", bold=True),
            _t("城市睡着以后", 110, 595, 770, 137, 80, "#efbf69", font=SERIF),
            Layer("rect", 116, 870, 103, 9, "#e9bf70"),
            _t("每周五   22:00    /    准时相见", 113, 919, 782, 75, 39, "#d4e6df"),
        ]),
        Project("新品发布", 1200, 1200, "#f2eeea", [
            _pic(458, 0, 742, 1200, artwork="studio"),
            Layer("rect", 0, 0, 582, 1200, "#f8f0e6"),
            _t("O R I G I N A L", 69, 67, 448, 66, 32, "#322720", font=SANS, bold=True),
            _t("向阳\n而生", 59, 242, 495, 457, 155, "#34261f", bold=True),
            _t("夏日限定系列", 71, 716, 470, 80, 53, "#754125"),
            Layer("rect", 73, 972, 340, 105, "#a54027", radius=53),
            _t("探索新品   →", 77, 970, 332, 104, 39, "#fff5ee", align=1),
            Layer("star", 946, 55, 195, 195, "#feae56", angle=7),
            _t("NEW", 941, 55, 205, 195, 45, "#452522", font=SANS, bold=True, align=1, angle=-12),
        ]),
        Project("花期请柬", 1080, 1620, "#fff6ec", [
            Layer("arch", 80, 75, 920, 1450, "#eac3bd"),
            Layer("arch", 101, 96, 878, 1408, "#f9e4df"),
            _t("A   G A R D E N   P A R T Y", 140, 240, 800, 70, 31, "#774436", font=SANS, align=1),
            _pic(294, 363, 492, 492, 246, artwork="blossom"),
            _t("花期有约", 125, 892, 830, 187, 126, "#713b3a", font=SERIF, align=1),
            _t("邀你来花园喝杯茶", 145, 1092, 790, 80, 47, "#93534d", align=1),
            Layer("rect", 474, 1224, 132, 3, "#a6685b"),
            _t("05.24   /   14:30\n白桦路 14 号", 139, 1260, 802, 165, 41, "#713b3a", align=1),
        ]),
        Project("镜头之间", 1600, 1000, "#16191d", [
            _pic(60, 62, 900, 870, artwork="dawn"),
            _pic(994, 62, 547, 510, artwork="dusk"),
            _t("CONTACT   SHEET", 996, 627, 540, 68, 38, "#e7bb72", font=SANS, bold=True),
            _t("镜头之间", 984, 697, 570, 148, 99, "#faf4de", font=SERIF),
            _t("01   —   02     /     城市漫游", 996, 863, 540, 70, 32, "#bbb7ad"),
        ]),
        Project("旅途卡片", 960, 1706, "#d0dfde", [
            _pic(0, 0, 960, 1706),
            Layer("rect", 0, 0, 960, 1706, "#0a3037", opacity=22, locked=True),
            _t("NORTH", 59, 55, 835, 187, 161, "#fffaeb", font=SANS, bold=True),
            _t("一路向北", 67, 241, 805, 106, 74, "#fffaeb"),
            Layer("rect", 68, 1344, 820, 3, "#fffaeb"),
            _t("38° 08' N", 64, 1360, 841, 146, 88, "#fffaeb", font=LATIN_SERIF),
            _t("翻过这一座山，就到家了。", 70, 1520, 818, 95, 42, "#fffaeb"),
        ]),
        Project("读书分享", 1240, 1754, "#f6f3da", [
            Layer("wave", -10, 879, 1260, 876, "#0b6557"),
            Layer("oval", 838, 745, 263, 263, "#f9b247"),
            _t("THE BOOK CLUB   /   VOL. 12", 86, 92, 1060, 96, 43, "#145145", font=SANS, bold=True),
            _t("翻开一页，\n遇见世界。", 70, 290, 1116, 459, 155, "#123932", font=SERIF, bold=True),
            _t("城市阅读计划", 87, 772, 727, 101, 66, "#145145"),
            _t("周末共读会", 83, 1368, 1010, 147, 94, "#fcf9dd", bold=True),
            _t("星期六  15:00    /    河畔图书馆三楼", 90, 1538, 1084, 111, 50, "#edebcf"),
        ]),
        Project("空白画布", 1200, 1200, "#ffffff", []),
    ]

"""Read static OFD page content and emit a temporary, searchable PDF using Qt.

Embedded TrueType/OpenType fonts remain private to the renderer. No scripts,
attachments, digital signatures or external resources are loaded. Paths inside
the package are ZIP keys only, never filesystem paths.
"""
from __future__ import annotations

from io import BytesIO
from dataclasses import dataclass
import math
from pathlib import Path
import posixpath
import re
import xml.etree.ElementTree as ET
from zipfile import ZipFile, BadZipFile, ZIP_DEFLATED, ZIP_STORED

from PIL import Image
from PySide6.QtCore import QByteArray, QFile, QIODevice, QMarginsF, QPointF, QRectF, QSizeF, Qt
from PySide6.QtGui import (
    QBrush, QColor, QFont, QFontMetricsF, QGradient, QGuiApplication, QImage,
    QLinearGradient, QPageLayout, QPageSize, QPainter, QPainterPath, QPdfWriter,
    QPen, QRadialGradient, QTransform, QRawFont, QGlyphRun, QPainterPathStroker,
)


MB = 1024 * 1024
FONT_NAMES = {"宋体": "SimSun", "黑体": "SimHei", "楷体": "KaiTi", "仿宋": "FangSong",
              "微软雅黑": "Microsoft YaHei", "楷体_GB2312": "KaiTi", "仿宋_GB2312": "FangSong"}
NUMBERS = re.compile(r"[+-]?(?:\d+\.?\d*|\.\d+)(?:[Ee][+-]?\d+)?|[A-Za-z]")
DRAWABLE = {"PageBlock", "TextObject", "ImageObject", "PathObject", "Layer", "CompositeObject"}
DEFAULT_COLOR_SPACE = object()


@dataclass
class _Face:
    name: str
    raw: QRawFont | None = None
    glyphs: int = 0


def _key(home, target):
    """Honor root-relative OFD references but never traverse above the package root."""
    target = target.replace("\\", "/").strip()
    if not target or "\0" in target or ":" in target or target.startswith("//") or len(target) > 2048:
        raise ValueError("OFD 内部路径无效。")
    parts = [] if target.startswith("/") or not home else home.split("/")
    for token in target.split("/"):
        if token in ("", "."):
            continue
        if token == "..":
            if not parts:
                raise ValueError("OFD 内部路径越界。")
            parts.pop()
        else:
            parts.append(token)
    return "/".join(parts)


class _Tree(ET.TreeBuilder):
    def __init__(self):
        super().__init__()
        self.depth = self.count = 0

    def doctype(self, *_):
        raise ValueError("OFD XML 不支持 DTD 或外部实体。")

    def start(self, tag, attrib):
        self.depth += 1
        self.count += 1
        if self.depth > 48 or self.count > 120000 or len(attrib) > 128:
            raise ValueError("OFD XML 结构过于复杂。")
        return super().start(tag.rsplit("}", 1)[-1], attrib)

    def end(self, tag):
        self.depth -= 1
        return super().end(tag.rsplit("}", 1)[-1])


class _Package:
    def __init__(self, z):
        self.archive = z
        self.parts = {}
        self.budget = 384 * MB
        self.image_pixels = 0
        self.fonts = {}
        self.font_bytes = 0
        self.draw_budget = 200000
        self.text_budget = 2000000
        self.vector_budget = 12 * MB
        self.pattern_budget = 50000
        if len(z.infolist()) > 12000 or sum(i.file_size for i in z.infolist()) > 256 * MB:
            raise ValueError("OFD 文件数量或解包大小超限。")
        for info in z.infolist():
            name = _key("", info.filename)
            if info.is_dir():
                continue
            if info.flag_bits & 1 or info.compress_type not in (ZIP_DEFLATED, ZIP_STORED):
                raise ValueError("不支持加密或特殊压缩的 OFD 文件。")
            if name in self.parts:
                raise ValueError("OFD 内部出现同名文件。")
            self.parts[name] = info

    def read(self, name, limit):
        info = self.parts.get(name)
        if info is None:
            raise ValueError(f"OFD 缺少内部资源 {name[:160]}")
        self.budget -= info.file_size
        if info.file_size > limit or self.budget < 0:
            raise ValueError("OFD 资源过大。")
        with self.archive.open(info) as stream:
            data = stream.read(limit + 1)
        if len(data) > limit:
            raise ValueError("OFD 资源超出限制。")
        return data

    def xml(self, name):
        raw = self.read(name, 8 * MB)
        try:
            return ET.fromstring(raw, parser=ET.XMLParser(target=_Tree()))
        except (ET.ParseError, LookupError) as exc:
            raise ValueError(f"OFD 结构不完整，请检查 {name[:160]}。") from exc

    def font(self, name, path):
        if not path or path not in self.parts:
            return _Face(name)
        if path in self.fonts:
            return self.fonts[path]
        info = self.parts[path]
        if len(self.fonts) >= 96 or info.file_size > 24 * MB or self.font_bytes + info.file_size > 72 * MB:
            return _Face(name)
        data = self.read(path, 24 * MB)
        self.font_bytes += len(data)
        face = _Face(name)
        if len(data) >= 12 and data[:4] in (b"\x00\x01\x00\x00", b"OTTO", b"true"):
            raw = QRawFont()
            raw.loadFromData(QByteArray(data), 100.0, QFont.HintingPreference.PreferNoHinting)
            if raw.isValid():
                count = int.from_bytes(bytes(raw.fontTable("maxp"))[4:6], "big")
                if count:
                    face.raw, face.glyphs = raw, count
        self.fonts[path] = face
        return face

    def image(self, name, *, mask=False):
        data = self.read(name, 32 * MB)
        try:
            with Image.open(BytesIO(data), formats=("PNG", "JPEG", "JPEG2000", "TIFF", "BMP", "GIF", "WEBP")) as im:
                pixels = im.width * im.height
                self.image_pixels += pixels
                if pixels > 32_000_000 or self.image_pixels > 200_000_000:
                    raise ValueError("文档内嵌图片超过预览尺寸限制。")
                if mask:
                    alpha = im.convert("RGBA").getchannel("A")
                    coverage = alpha if alpha.getextrema() != (255, 255) else im.convert("L")
                    return QImage(coverage.tobytes(), im.width, im.height, im.width,
                                  QImage.Format.Format_Grayscale8).copy()
                rgba = im.convert("RGBA").tobytes()
                return QImage(rgba, im.width, im.height, im.width * 4, QImage.Format.Format_RGBA8888).copy()
        except (OSError, Image.DecompressionBombError) as exc:
            raise ValueError(f"无法解码 OFD 图片资源 {name[:160]}。") from exc


def _num(v):
    number = float(v)
    if not math.isfinite(number) or abs(number) > 1_000_000:
        raise ValueError("OFD 坐标超出支持范围。")
    return number


def _nums(data, count):
    parts = data.replace(",", " ").split()
    if len(parts) != count:
        raise ValueError("OFD 图元的坐标数量不正确。")
    return [_num(s) for s in parts]


def _offsets(data, length):
    """Expand the OFD 'g N value' run-length form only as far as the text requires."""
    if not data:
        return []
    tokens = data.split()
    values = []
    i = 0
    while i < len(tokens) and len(values) < length:
        repeat = 1
        if tokens[i].lower() == "g":
            if i + 2 >= len(tokens):
                raise ValueError("OFD 字符间距无效。")
            repeat = int(tokens[i + 1])
            if not 0 <= repeat <= 1_000_000:
                raise ValueError("OFD 字符间距重复次数超限。")
            i += 2
        values.extend([_num(tokens[i])] * min(length - len(values), repeat))
        i += 1
    return values


def _color(value, resources=None, fallback="0 0 0"):
    maximum = 255
    if isinstance(value, ET.Element):
        alpha = int(_num(value.get("Alpha", 255)))
        palette = (resources or {}).get(value.get("ColorSpace", DEFAULT_COLOR_SPACE))
        has_space = isinstance(palette, ET.Element) and palette.tag == "ColorSpace"
        if has_space:
            bits = int(palette.get("BitsPerComponent", 8))
            if bits not in (1, 2, 4, 8, 16):
                raise ValueError("OFD 颜色分量位数无效。")
            maximum = (1 << bits) - 1
        if value.get("Index") is not None and has_space:
            entries = palette.find("Palette")
            index = int(value.get("Index"))
            value = (entries[index].text if entries is not None and 0 <= index < len(entries) else fallback)
        else:
            value = value.get("Value", fallback)
    else:
        alpha = 255
    value = value or fallback
    if re.fullmatch(r"#[a-fA-F0-9]{6}", value):
        color = QColor(value)
    else:
        channels = [int(x[1:], 16) if x.startswith("#") else _num(x) for x in value.split()]
        components = [round(max(0, min(maximum, n)) * 255 / maximum) for n in channels]
        if len(components) == 4:
            color = QColor.fromCmyk(*components)
        elif len(components) == 3:
            color = QColor(*components)
        elif len(components) == 1:
            color = QColor(*(components * 3))
        else:
            color = QColor("black")
    color.setAlpha(max(0, min(255, alpha)))
    return color


def _fill(value, resources):
    if isinstance(value, ET.Element):
        for node in value:
            if node.tag not in ("AxialShd", "RadialShd"):
                continue
            start = QPointF(*_nums(node.get("StartPoint", "0 0"), 2))
            end = QPointF(*_nums(node.get("EndPoint", "0 0"), 2))
            if node.tag == "AxialShd":
                axis = end - start
                length = math.hypot(axis.x(), axis.y())
                if node.get("MapUnit") and length > 0:
                    end = start + axis * (_num(node.get("MapUnit")) / length)
                gradient = QLinearGradient(start, end)
            else:
                gradient = QRadialGradient(end, _num(node.get("EndRadius", 1)),
                                           start, _num(node.get("StartRadius", 0)))
            spread = {"Repeat": QGradient.Spread.RepeatSpread, "Reflect": QGradient.Spread.ReflectSpread}
            gradient.setSpread(spread.get(node.get("MapType"), QGradient.Spread.PadSpread))
            stops = node.findall("Segment")
            if len(stops) > 1024:
                raise ValueError("OFD 渐变节点过多。")
            for i, stop in enumerate(stops):
                where = _num(stop.get("Position", i / max(1, len(stops)-1)))
                color = _color(stop.find("Color"), resources)
                alpha = max(0, min(255, _num(value.get("Alpha", 255))))
                color.setAlpha(round(color.alpha() * alpha / 255))
                gradient.setColorAt(max(0, min(1, where)), color)
            return QBrush(gradient)
    return QBrush(_color(value, resources))


def _pen(style, resources, key="StrokeColor", width=.35):
    pen = QPen(_fill(style.get(key), resources), max(0.01, _num(style.get("LineWidth", width))))
    caps = {"Square": Qt.PenCapStyle.SquareCap, "Round": Qt.PenCapStyle.RoundCap}
    joins = {"Round": Qt.PenJoinStyle.RoundJoin, "Bevel": Qt.PenJoinStyle.BevelJoin}
    pen.setCapStyle(caps.get(style.get("Cap"), Qt.PenCapStyle.FlatCap))
    pen.setJoinStyle(joins.get(style.get("Join"), Qt.PenJoinStyle.MiterJoin))
    pen.setMiterLimit(max(1, _num(style.get("MiterLimit", 4))))
    if style.get("DashPattern"):
        pattern = [_num(v) / pen.widthF() for v in style["DashPattern"].split()]
        if pattern and len(pattern) % 2 == 0 and min(pattern) > 0:
            pen.setDashPattern(pattern)
            pen.setDashOffset(_num(style.get("DashOffset", 0)) / pen.widthF())
    return pen


def _style(node, inherited, resources):
    params = []
    ref = node.get("DrawParam")
    while ref and ref in resources:
        if len(params) >= 16:
            raise ValueError("OFD 绘图参数存在循环或嵌套过深。")
        entry = resources[ref]
        if not isinstance(entry, ET.Element) or entry.tag != "DrawParam":
            raise ValueError("OFD 绘图参数引用无效。")
        params.append(entry)
        ref = entry.get("Relative")
    values = inherited.copy()
    for item in [*reversed(params), node]:
        values.update(item.attrib)
        for name in ("FillColor", "StrokeColor"):
            child = item.find(name)
            if child is not None:
                values[name] = child
    return values


def _arc(path, rx, ry, rotation, large, sweep, x, y):
    """Map endpoint-form ellipse to the rotated unit circle and append cubic segments."""
    start = path.currentPosition()
    rx, ry = abs(rx), abs(ry)
    dx = (start.x() - x) / 2
    dy = (start.y() - y) / 2
    if min(rx, ry) < 1e-7 or math.hypot(dx, dy) < 1e-7:
        path.lineTo(x, y)
        return
    angle = math.radians(rotation)
    c, s = math.cos(angle), math.sin(angle)
    u, v = (dx*c + dy*s) / rx, (-dx*s + dy*c) / ry
    shrink = max(1.0, math.hypot(u, v))
    u, v, rx, ry = u / shrink, v / shrink, rx * shrink, ry * shrink
    if max(rx, ry) > 1e7:
        raise ValueError("OFD 圆弧半径超限。")
    center_scale = math.sqrt(max(0, 1 / (u*u + v*v) - 1)) * (1 if bool(large) != bool(sweep) else -1)
    cx, cy = center_scale * v, -center_scale * u
    a = math.atan2(v - cy, u - cx)
    delta = (math.atan2(-v - cy, -u - cx) - a) % math.tau
    if not sweep:
        delta -= math.tau
    steps = max(1, math.ceil(abs(delta) / (math.pi / 2)))
    step = delta / steps
    handle = 4 / 3 * math.tan(step / 4)

    def point(t, tangent=0):
        ex = rx * (cx + math.cos(t) - tangent * math.sin(t))
        ey = ry * (cy + math.sin(t) + tangent * math.cos(t))
        return QPointF(x + dx + c*ex - s*ey, y + dy + s*ex + c*ey)

    for i in range(steps):
        b = a + step
        path.cubicTo(point(a, handle), point(b, -handle), point(b) if i + 1 < steps else QPointF(x, y))
        a = b


def _path(abbreviated):
    if len(abbreviated) > 2 * MB:
        raise ValueError("OFD 矢量图形过于复杂。")
    tokens = NUMBERS.findall(abbreviated)
    path = QPainterPath()
    i = 0
    widths = {"M": 2, "S": 2, "L": 2, "Q": 4, "B": 6, "C": 0, "A": 7}
    while i < len(tokens):
        cmd = tokens[i].upper()
        i += 1
        if cmd not in widths or len(tokens) - i < widths[cmd]:
            raise ValueError("OFD 路径指令无效。")
        n = widths[cmd]
        values = [_num(t) for t in tokens[i:i + n]]
        i += n
        if cmd in ("M", "S"):
            path.moveTo(*values)
        elif cmd == "L":
            path.lineTo(*values)
        elif cmd == "B":
            path.cubicTo(*values)
        elif cmd == "Q":
            path.quadTo(*values)
        elif cmd == "C":
            path.closeSubpath()
        elif cmd == "A":
            _arc(path, *values)
    return path


def _bool(value):
    return str(value).lower() not in ("0", "false", "no")


def _clip_paths(p, node, resources, pkg):
    """Union the painted areas of a clip, then intersect consecutive clips."""
    for clip in node.findall("Clips/Clip"):
        bounds = QPainterPath()
        for area in clip.findall("Area"):
            inherited = _style(area, {}, resources)
            for shape in area:
                if shape.tag not in ("Path", "Text"):
                    continue
                style = _style(shape, inherited, resources)
                x, y, w, h = _nums(shape.get("Boundary", "0 0 0 0"), 4)
                if shape.tag == "Text":
                    path = QPainterPath()
                    p.save()
                    try:
                        _draw_text(p, shape, style, resources, pkg, path)
                    finally:
                        p.restore()
                else:
                    data = shape.findtext("AbbreviatedData") or ""
                    pkg.vector_budget -= len(data)
                    if pkg.vector_budget < 0:
                        raise ValueError("OFD 路径总长度过大。")
                    path = _path(data)
                if style.get("Rule") != "Even-Odd":
                    path.setFillRule(Qt.FillRule.WindingFill)
                if _bool(style.get("Stroke", False)):
                    pen = _pen(style, resources)
                    stroke = QPainterPathStroker(pen).createStroke(path)
                    path = path.united(stroke) if _bool(style.get("Fill", shape.tag == "Text")) else stroke
                elif not _bool(style.get("Fill", True)):
                    continue
                if shape.get("CTM"):
                    path = QTransform(*_nums(shape.get("CTM"), 6)).map(path)
                if min(w, h) > 0 and not QRectF(0, 0, w, h).contains(path.boundingRect()):
                    box = QPainterPath()
                    box.addRect(0, 0, w, h)
                    path = path.intersected(box)
                path.translate(x, y)
                if area.get("CTM"):
                    path = QTransform(*_nums(area.get("CTM"), 6)).map(path)
                if bounds.isEmpty():
                    bounds = path
                elif bounds.fillRule() == path.fillRule() and not bounds.boundingRect().intersects(path.boundingRect()):
                    bounds.addPath(path)
                else:
                    # addPath alone cancels oppositely wound overlapping areas.
                    bounds = bounds.united(path)
        if bounds.isEmpty():
            return False
        p.setClipPath(bounds, Qt.ClipOperation.IntersectClip)
    return True


def _glyph_map(node, face):
    mapping = {}
    if not face.raw:
        return mapping
    for transform in node.findall("CGTransform"):
        start = int(transform.get("CodePosition", "0"))
        count = int(transform.get("CodeCount", "1"))
        gids = [int(v) for v in (transform.findtext("Glyphs") or "").split()]
        if (not gids or not 1 <= count <= 200000 or start < 0 or
                int(transform.get("GlyphCount", len(gids))) != len(gids) or
                any(not 0 < g < face.glyphs for g in gids)):
            continue
        mapping[start] = count, gids
    return mapping


def _characters(raw, custom, offset, pkg):
    """Expand embedded ligatures and one-to-many mappings before applying glyph offsets."""
    pos = 0
    while pos < len(raw):
        item = custom.get(offset + pos)
        if not item or pos + item[0] > len(raw):
            yield raw[pos], None
            pos += 1
            continue
        count, gids = item
        pkg.text_budget -= max(0, len(gids) - count)
        if len(gids) > 200000 or pkg.text_budget < 0:
            raise ValueError("OFD 字形数量过多。")
        for n, glyph in enumerate(gids):
            start, end = n*count // len(gids), (n+1)*count // len(gids)
            yield raw[pos + start:pos + max(start+1, end)], glyph
        pos += count


def _draw_text(p, node, style, resources, pkg, clip_path=None):
    face = resources.get(node.get("Font"))
    if not isinstance(face, _Face):
        face = _Face("Microsoft YaHei")
    font = QFont(FONT_NAMES.get(face.name, face.name))
    font.setPixelSize(100)
    font.setItalic(_bool(style.get("Italic", False)))
    font.setBold(_num(style.get("Weight", 400)) >= 600 or _bool(style.get("Bold", False)))
    fill = _bool(style.get("Fill", True))
    stroke = _bool(style.get("Stroke", False))
    ink = style.get("FillColor")
    special = stroke or (isinstance(ink, ET.Element) and len(ink) > 0)
    if not fill and not stroke and clip_path is None:
        return
    p.setFont(font)
    p.setPen(_color(ink, resources))
    factor = _num(style.get("Size", 3.5)) / 100
    hscale = _num(style.get("HScale", 1))
    if factor <= 0 or factor > 10 or hscale <= 0 or hscale > 100:
        raise ValueError("OFD 文字尺寸无效。")
    reading = _num(style.get("ReadDirection", 0))
    direction = math.radians(reading)
    turn = _num(style.get("CharDirection", 0))
    metrics = QFontMetricsF(font, p.device())
    custom = _glyph_map(node, face)
    offset = 0
    outline = QPainterPath()
    outline.setFillRule(Qt.FillRule.WindingFill)
    origin_x, origin_y = 0, factor * 85
    for code in node.findall("TextCode"):
        raw = code.text or ""
        pkg.text_budget -= len(raw)
        if len(raw) > 200000 or pkg.text_budget < 0:
            raise ValueError("OFD 单个文字对象过长。")
        origin_x = x = _num(code.get("X", origin_x))
        origin_y = y = _num(code.get("Y", origin_y))
        if not (face.raw or direction or turn or code.get("DeltaX") or code.get("DeltaY")):
            # Keep runs intact for Qt shaping, kerning and combining marks.
            chars = [(raw, None)]
        else:
            chars = _characters(raw, custom, offset, pkg)
        dx, dy = (_offsets(code.get(key), 200000 if custom else len(raw)) for key in ("DeltaX", "DeltaY"))
        for i, (char, glyph) in enumerate(chars):
            placement = QTransform()
            placement.translate(x, y)
            if turn:
                placement.rotate(turn)
            placement.scale(factor * hscale, factor)
            if glyph is None and face.raw:
                indexes = face.raw.glyphIndexesForString(char)
                glyph = indexes[0] if len(indexes) == 1 and 0 < indexes[0] < face.glyphs else None
            if special or clip_path is not None:
                if glyph:
                    shape = face.raw.pathForGlyph(glyph)
                else:
                    shape = QPainterPath()
                    shape.addText(QPointF(), font, char)
                outline.addPath(placement.map(shape))
            else:
                p.save()
                try:
                    p.setWorldTransform(placement, True)
                    if glyph:
                        run = QGlyphRun()
                        run.setRawFont(face.raw)
                        run.setGlyphIndexes([glyph])
                        run.setPositions([QPointF()])
                        run.setSourceString(char)
                        run.setStringIndexes([0])
                        p.drawGlyphRun(QPointF(), run)
                    else:
                        p.drawText(QPointF(0, 0), char)
                finally:
                    p.restore()
            advance = (face.raw.advancesForGlyphIndexes([glyph])[0].x() if glyph else
                       metrics.horizontalAdvance(char)) * factor * hscale
            if (reading - turn) % 180 == 90:
                # In the absence of explicit deltas, upright vertical runs advance
                # by one em. HScale changes glyph width, not the line's pitch.
                advance = factor * 100
            x += dx[min(i, len(dx)-1)] if dx else (0 if dy else advance * math.cos(direction))
            y += dy[min(i, len(dy)-1)] if dy else (0 if dx else advance * math.sin(direction))
        offset += len(raw)
    if clip_path is not None:
        clip_path.addPath(outline)
    elif special:
        return outline


class _Document:
    def __init__(self, package, doc_path):
        self.pkg = package
        self.home = posixpath.dirname(doc_path)
        root = package.xml(doc_path)
        self.resources = {}
        self.templates = {}
        self.annotations = {}
        self.active_units = set()
        self.active_patterns = set()
        self.pages = root.findall("Pages/Page")
        self.default_area = root.findtext("CommonData/PageArea/PhysicalBox", "0 0 210 297")
        if root.findtext("Annotations"):
            index = _key(self.home, root.findtext("Annotations"))
            for ref in package.xml(index).findall("Page"):
                if ref.findtext("FileLoc"):
                    loc = _key(posixpath.dirname(index), ref.findtext("FileLoc"))
                    self.annotations.setdefault(ref.get("PageID"), []).append(loc)
        for child in sorted(root.findall("CommonData/*"), key=lambda element: element.tag != "PublicRes"):
            if child.tag in ("DocumentRes", "PublicRes"):
                self._load_resources(self.resources, _key(self.home, child.text or ""))
            elif child.tag == "TemplatePage":
                self.templates[child.get("ID")] = (_key(self.home, child.get("BaseLoc", "")),
                                                    child.get("ZOrder", "Background"))
        default_space = root.findtext("CommonData/DefaultCS")
        if default_space:
            self.resources[DEFAULT_COLOR_SPACE] = self.resources.get(default_space.strip())

    def _load_resources(self, resources, path):
        root = self.pkg.xml(path)
        base = _key(posixpath.dirname(path), root.get("BaseLoc") or ".")
        for item in root.findall("*/*"):
            key = item.get("ID")
            if not key:
                continue
            if item.tag == "Font":
                family = item.get("FamilyName") or item.get("FontName", "Microsoft YaHei")
                file = item.findtext("FontFile")
                resources[key] = self.pkg.font(family, _key(base, file) if file else None)
            elif item.tag == "MultiMedia" and item.get("Type", "Image") == "Image":
                resources[key] = _key(base, item.findtext("MediaFile") or "")
            elif item.tag in ("DrawParam", "CompositeGraphicUnit", "VectorG", "ColorSpace"):
                resources[key] = item

    def _image(self, p, node, resources, width, height):
        media = resources.get(node.get("ResourceID"))
        try:
            if not isinstance(media, str):
                raise ValueError("OFD 内嵌图片引用无效。")
            image = self.pkg.image(media)
        except ValueError:
            replacement = resources.get(node.get("Substitution"))
            if not isinstance(replacement, str):
                raise
            image = self.pkg.image(replacement)
        mask_name = resources.get(node.get("ImageMask"))
        if isinstance(mask_name, str):
            mask = self.pkg.image(mask_name, mask=True).scaled(image.size())
            image.setAlphaChannel(mask)
        p.save()
        try:
            if node.get("CTM"):
                p.setWorldTransform(QTransform(*_nums(node.get("CTM"), 6)), True)
                p.drawImage(QRectF(0, 0, 1, 1), image)
            else:
                p.drawImage(QRectF(0, 0, width, height), image)
        finally:
            p.restore()
        border = node.find("Border")
        if border is not None and _num(border.get("LineWidth", .353)) > 0:
            p.setPen(_pen(dict(border.attrib, BorderColor=border.find("BorderColor")), resources, "BorderColor"))
            p.setBrush(Qt.BrushStyle.NoBrush)
            rx = _num(border.get("HorizonalCornerRadius", border.get("HorizontalCornerRadius", 0)))
            ry = _num(border.get("VerticalCornerRadius", 0))
            p.drawRoundedRect(QRectF(0, 0, width, height), rx, ry)

    def _unit(self, p, node, resources, w, h):
        key = node.get("ResourceID")
        unit = resources.get(key)
        if not isinstance(unit, ET.Element) or unit.tag not in ("CompositeGraphicUnit", "VectorG"):
            raise ValueError("OFD 复合图元引用无效。")
        if key in self.active_units or len(self.active_units) >= 12:
            raise ValueError("OFD 复合图元存在循环或嵌套过深。")
        self.active_units.add(key)
        try:
            width, height = _num(unit.get("Width", w)), _num(unit.get("Height", h))
            if min(width, height) <= 0:
                raise ValueError("OFD 复合图元尺寸无效。")
            if not node.get("CTM") and min(w, h) > 0:
                p.scale(w/width, h/height)
            p.setClipRect(QRectF(0, 0, width, height), Qt.ClipOperation.IntersectClip)
            for item in unit.findall("Content/*"):
                self._draw(p, item, {}, resources)
        finally:
            self.active_units.remove(key)

    def _paint(self, p, path, style, resources, *, text=False):
        for action, default in (("Fill", text), ("Stroke", not text)):
            if not _bool(style.get(action, default)):
                continue
            ink = style.get(action + "Color")
            pattern = ink.find("Pattern") if isinstance(ink, ET.Element) else None
            pen = _pen(style, resources, width=.25 if text else .35) if action == "Stroke" else None
            if pattern is not None:
                area = QPainterPathStroker(pen).createStroke(path) if pen else path
                self._tile(p, area, pattern, ink.get("Alpha", 255), resources)
            elif pen:
                p.strokePath(path, pen)
            else:
                p.fillPath(path, _fill(ink, resources))

    def _tile(self, p, path, pattern, alpha, resources):
        """Draw only cells intersecting the target, preserving vector and text content."""
        if pattern in self.active_patterns or len(self.active_patterns) >= 6:
            raise ValueError("OFD 底纹存在循环或嵌套过深。")
        cell = pattern.find("CellContent")
        w, h = _num(pattern.get("Width", 0)), _num(pattern.get("Height", 0))
        if cell is None or min(w, h) < .001:
            raise ValueError("OFD 底纹缺少单元或尺寸无效。")
        sx, sy = max(w, _num(pattern.get("XStep", w))), max(h, _num(pattern.get("YStep", h)))
        reflect = pattern.get("ReflectMethod")
        matrix = QTransform(*_nums(pattern.get("CTM", "1 0 0 1 0 0"), 6))
        if pattern.get("RelativeTo") == "Page":
            inverse, valid = p.worldTransform().inverted()
            if not valid:
                return
            matrix = matrix * self.page_transform * inverse
        inverse, valid = matrix.inverted()
        if not valid or path.isEmpty():
            return
        bounds = path.boundingRect()
        if p.hasClipping():
            bounds = bounds.intersected(p.clipBoundingRect())
        if bounds.isEmpty():
            return
        bounds = inverse.mapRect(bounds)
        left, right = math.floor(bounds.left()/sx), math.ceil(bounds.right()/sx)
        top, bottom = math.floor(bounds.top()/sy), math.ceil(bounds.bottom()/sy)
        self.pkg.pattern_budget -= (right - left) * (bottom - top)
        if self.pkg.pattern_budget < 0:
            raise ValueError("OFD 底纹单元过多。")
        self.active_patterns.add(pattern)
        p.save()
        try:
            p.setClipPath(path, Qt.ClipOperation.IntersectClip)
            p.setOpacity(p.opacity() * max(0, min(1, _num(alpha)/255)))
            p.setWorldTransform(matrix, True)
            for row in range(top, bottom):
                flip_y = row % 2 and reflect in ("Row", "RowAndColumn")
                for col in range(left, right):
                    flip_x = col % 2 and reflect in ("Column", "RowAndColumn")
                    p.save()
                    try:
                        p.translate(col*sx + (w if flip_x else 0), row*sy + (h if flip_y else 0))
                        p.scale(-1 if flip_x else 1, -1 if flip_y else 1)
                        p.setClipRect(QRectF(0, 0, w, h), Qt.ClipOperation.IntersectClip)
                        for item in cell:
                            self._draw(p, item, {}, resources)
                    finally:
                        p.restore()
        finally:
            p.restore()
            self.active_patterns.remove(pattern)

    def _draw(self, p, node, inherited, resources):
        if node.tag not in DRAWABLE or not _bool(node.get("Visible", True)):
            return
        self.pkg.draw_budget -= 1
        if self.pkg.draw_budget < 0:
            raise ValueError("OFD 图元过多。")
        style = _style(node, inherited, resources)
        if node.tag in ("Layer", "PageBlock"):
            for child in node:
                self._draw(p, child, style, resources)
            return
        x, y, width, height = _nums(node.get("Boundary", "0 0 0 0"), 4)
        p.save()
        try:
            p.translate(x, y)
            if min(width, height) > 0:
                p.setClipRect(QRectF(0, 0, width, height), Qt.ClipOperation.IntersectClip)
            p.setOpacity(p.opacity() * max(0, min(1, _num(style.get("Alpha", 255)) / 255)))
            if not _clip_paths(p, node, resources, self.pkg):
                return
            if node.tag == "ImageObject":
                self._image(p, node, resources, width, height)
                return
            if node.get("CTM"):
                p.setWorldTransform(QTransform(*_nums(node.get("CTM"), 6)), True)
            if node.tag == "CompositeObject":
                self._unit(p, node, resources, width, height)
            elif node.tag == "TextObject":
                outline = _draw_text(p, node, style, resources, self.pkg)
                if outline is not None:
                    self._paint(p, outline, style, resources, text=True)
            elif node.tag == "PathObject":
                data = node.findtext("AbbreviatedData") or ""
                self.pkg.vector_budget -= len(data)
                if self.pkg.vector_budget < 0:
                    raise ValueError("OFD 路径总长度过大。")
                path = _path(data)
                if style.get("Rule") != "Even-Odd":
                    path.setFillRule(Qt.FillRule.WindingFill)
                self._paint(p, path, style, resources)
        finally:
            p.restore()

    def _page_resources(self, page, path):
        resources = self.resources.copy()
        for res in page.findall("PageRes"):
            resource = _key(posixpath.dirname(path), res.text or "")
            if resource not in self.pkg.parts:
                resource = _key(self.home, res.text or "")
            self._load_resources(resources, resource)
        return resources

    def _content(self, painter, page, path, resources=None):
        if resources is None:
            resources = self._page_resources(page, path)
        for node in page.findall("Content/*"):
            self._draw(painter, node, {}, resources)

    def _annotations(self, painter, items, resources, below):
        """Render visible static annotation appearances, including Stamp artwork only."""
        for item in items:
            if not _bool(item.get("Visible", True)) or (item.get("Type") == "Watermark") != below:
                continue
            appearance = item.find("Appearance")
            if appearance is None or not _bool(appearance.get("Visible", True)):
                continue
            x, y, w, h = _nums(appearance.get("Boundary", "0 0 0 0"), 4)
            painter.save()
            try:
                painter.translate(x, y)
                if w > 0 and h > 0:
                    painter.setClipRect(QRectF(0, 0, w, h), Qt.ClipOperation.IntersectClip)
                if appearance.get("CTM"):
                    painter.setWorldTransform(QTransform(*_nums(appearance.get("CTM"), 6)), True)
                alpha = _num(appearance.get("Alpha", item.get("Alpha", 255)))
                painter.setOpacity(painter.opacity() * max(0, min(1, alpha / 255)))
                for child in appearance:
                    self._draw(painter, child, {}, resources)
            finally:
                painter.restore()

    def render(self, writer, painter, ref):
        path = _key(self.home, ref.get("BaseLoc", ""))
        page = self.pkg.xml(path)
        x, y, w, h = _nums(page.findtext("Area/PhysicalBox") or self.default_area, 4)
        if min(w, h) < 1 or max(w, h) > 5000:
            raise ValueError("OFD 页面尺寸超限。")
        size = QPageSize(QSizeF(w, h), QPageSize.Unit.Millimeter, "OFD", QPageSize.SizeMatchPolicy.ExactMatch)
        layout = QPageLayout(size, QPageLayout.Orientation.Portrait, QMarginsF())
        if not writer.setPageLayout(layout):
            raise ValueError("无法设置 OFD 页面的纸张尺寸。")
        if not (writer.newPage() if painter.isActive() else painter.begin(writer)):
            raise OSError("无法创建 PDF 页面。")
        painter.save()
        try:
            scale = writer.resolution() / 25.4
            painter.scale(scale, scale)
            painter.translate(-x, -y)
            self.page_transform = painter.worldTransform()
            items = []
            for annotations in self.annotations.get(ref.get("ID"), []):
                items.extend(self.pkg.xml(annotations).findall("Annot"))
            resources = self._page_resources(page, path)
            self._annotations(painter, items, resources, below=True)
            foreground = []
            for template in page.findall("Template"):
                item = self.templates.get(template.get("TemplateID"))
                if item is None:
                    raise ValueError("OFD 引用了未定义的页面模板。")
                loc, z = item
                if template.get("ZOrder", z) == "Foreground":
                    foreground.append(loc)
                else:
                    self._content(painter, self.pkg.xml(loc), loc)
            self._content(painter, page, path, resources)
            for loc in foreground:
                self._content(painter, self.pkg.xml(loc), loc)
            self._annotations(painter, items, resources, below=False)
        finally:
            painter.restore()


def _write(package, device):
    root = package.xml("OFD.xml")
    writer = QPdfWriter(device)
    writer.setCreator("千千看图")
    writer.setTitle("OFD 静态预览")
    writer.setResolution(254)
    painter = QPainter()
    count = 0
    try:
        for ref in root.findall("DocBody/DocRoot"):
            document = _Document(package, _key("", ref.text or ""))
            count += len(document.pages)
            if count > 1000:
                raise ValueError("OFD 预览最多支持 1000 页。")
            for page in document.pages:
                document.render(writer, painter, page)
        if not count:
            raise ValueError("OFD 中没有可预览的页面。")
    finally:
        if painter.isActive() and not painter.end():
            raise OSError("生成 PDF 预览时出错。")


def convert(src: str, dest: str) -> None:
    """Create a new PDF. The caller owns the new file and its lifetime."""
    if not isinstance(QGuiApplication.instance(), QGuiApplication):
        raise RuntimeError("请先启动 Qt 图形界面。")
    if Path(src).stat().st_size > 256 * MB:
        raise ValueError("OFD 文件过大，不能预览。")
    if Path(dest).exists():
        raise FileExistsError(dest)
    try:
        with ZipFile(src) as z:
            package = _Package(z)
            out = QFile(str(dest))
            if not out.open(QIODevice.OpenModeFlag.WriteOnly | QIODevice.OpenModeFlag.NewOnly):
                raise OSError(out.errorString())
            try:
                _write(package, out)
                if not out.flush() or out.size() < 10:
                    raise OSError(out.errorString() or "未能写入 PDF。")
            except BaseException:
                out.close()
                out.remove()
                raise
            finally:
                out.close()
    except BadZipFile as exc:
        raise ValueError("OFD 容器不完整或格式不正确。") from exc

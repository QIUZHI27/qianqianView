"""千千看图 batch tools. Processing functions keep UI state out of the worker."""
from __future__ import annotations

import io
import json
import math
import os
import re
import tempfile
from contextlib import closing, contextmanager, ExitStack
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path
from uuid import uuid4

from PIL import Image, ImageDraw, ImageFont, ImageOps
from PySide6.QtCore import Qt, QThread, QUrl, QRectF, QSize, QStandardPaths, Signal, QTimer
from PySide6.QtGui import (
    QColor, QDesktopServices, QFont, QFontMetrics, QImage, QPageLayout, QPageSize,
    QIcon, QPainter, QPen, QPixmap, QTransform,
)
from PySide6.QtPrintSupport import QPrinter, QPrinterInfo, QPrintPreviewDialog
from PySide6.QtWidgets import (
    QAbstractItemView, QBoxLayout, QButtonGroup, QCheckBox, QColorDialog, QComboBox, QDialogButtonBox, QInputDialog, QTabWidget,
    QDialog, QFileDialog, QFontDialog, QFormLayout, QGridLayout, QHBoxLayout, QHeaderView, QLabel,
    QLineEdit, QListWidget, QMessageBox, QProgressBar, QPushButton, QRadioButton, QScrollArea, QSizePolicy, QSpinBox,
    QSlider, QStackedWidget, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from images import FORMATS as INPUT_FORMATS, natural, open_image, qimage, resize_filter
from formats import managed
from localdata import OFD_PREFIX, PRODUCT, SCRATCH_PREFIXES


ORIGINAL = "使用原始图像格式"
FORMATS = {"JPEG": ".jpg", "PNG": ".png", "WEBP": ".webp", "BMP": ".bmp",
           "TIFF": ".tif", "GIF": ".gif", "AVIF": ".avif", "ICO": ".ico",
           "HEIF": ".heic", "JPEG2000": ".jp2"}
ALIASES = {"JPEG": {".jpe", ".jpeg", ".jfif"}, "TIFF": {".tiff"},
           "PNG": {".apng"}, "HEIF": {".heif"}}
MODES = {"convert": "格式与尺寸", "rename": "批量重命名", "pdf": "图片转 PDF",
         "collage": "拼图", "gif": "制作 GIF", "print": "排版打印", "orient": "批量照片转正"}
MASK = "图片 (" + " ".join("*." + ext for ext in sorted(INPUT_FORMATS)) + ")"
SIZES = ["原始尺寸", "等比缩放至框内", "指定宽度", "指定高度", "固定宽高", "百分比", "居中裁剪填满"]
THUMBNAIL_MODE = len(SIZES)
THUMBNAIL_LABEL = "缩略图（长边 100 像素）"
POSITIONS = ["右下", "底部居中", "左下", "右侧居中", "正中", "左侧居中", "右上", "顶部居中", "左上"]
MAX_PIXELS = 64_000_000
ANIMATED_OUTPUTS = {"GIF", "WEBP", "PNG"}
PRESETS = ((640, 480), (800, 600), (1024, 768), (1280, 720), (1920, 1080),
           (2560, 1440), (3840, 2160), (1080, 1080), (1080, 1920))
EXIF_TRANSPOSE = {2: Image.Transpose.FLIP_LEFT_RIGHT, 3: Image.Transpose.ROTATE_180,
                  4: Image.Transpose.FLIP_TOP_BOTTOM, 5: Image.Transpose.TRANSPOSE,
                  6: Image.Transpose.ROTATE_270, 7: Image.Transpose.TRANSVERSE,
                  8: Image.Transpose.ROTATE_90}


def check_name(name):
    if (not name.strip(" .") or name[-1] in " ." or re.search(r'[\\/:*?"<>|\x00-\x1f]', name)
            or len(name.encode("utf-16-le")) > 510
            or re.fullmatch(r"(?i)CON|AUX|PRN|NUL|CONIN\$|CONOUT\$|(?:COM|LPT)[0-9¹²³]",
                            name.split(".")[0].rstrip())):
        raise ValueError(f"无效的文件名「{name}」")
    return name


def _key(path):
    return str(path.absolute()).casefold()


def _unique(path):
    candidate = path
    i = 1
    while os.path.lexists(candidate):
        i += 1
        candidate = path.with_name(f"{path.stem} ({i}){path.suffix}")
    return candidate


def _move(src, dest):
    """Windows rename fails atomically if a destination already exists."""
    if os.name == "nt":
        os.rename(src, dest)
    else:
        os.link(src, dest)
        src.unlink()


def export_file(folder, filename, write):
    """Commit a complete file with a never-overwrite name."""
    path = folder / check_name(filename)
    folder.mkdir(parents=True, exist_ok=True)
    temp = tempfile.NamedTemporaryFile(dir=folder, delete=False, prefix=".千千看图-", suffix=".part")
    try:
        with temp:
            write(temp)
        final = _unique(path)
        _move(Path(temp.name), final)
        return final
    finally:
        Path(temp.name).unlink(missing_ok=True)


def rename_plan(paths, template="{序号}_{原名}", start=1, digits=3, step=1,
                find="", replace="", case=0, extension=0, insertion="", position=0,
                delete=0, resolve=False, sequence=0, new_extension="", *, prefix="", suffix="",
                delete_at=None, remove_text="", pad=True):
    if not paths:
        raise ValueError("请先添加文件。")
    if new_extension and not re.fullmatch(r"\.?[A-Za-z0-9]{1,12}", new_extension):
        raise ValueError("请填写有效扩展名，例如 jpg。")
    if step < 1 or start < 0 or not 1 <= digits <= 12 or sequence not in (0, 1, 2):
        raise ValueError("编号起点、增量或补齐位数无效。")
    if sequence and start < 1:
        raise ValueError("字母编号从 1 开始。")
    changes = {}
    for i, src in enumerate(paths):
        stem = src.stem.replace(find, replace) if find else src.stem
        index = start + i * step
        serial = str(index).zfill(digits) if pad else str(index)
        if sequence:
            serial = ""
            while index:
                index, rem = divmod(index - 1, 26)
                serial = chr((65 if sequence == 1 else 97) + rem) + serial
        parts = {"序号": serial,
                 "原名": stem, "文件夹": src.parent.name}
        if "{日期}" in template:
            parts["日期"] = datetime.fromtimestamp(src.stat().st_mtime).strftime("%Y%m%d")
        pattern = template.replace("#", "{序号}").replace("*", "{原名}")
        name = re.sub(r"\{([^{}]*)\}", lambda m: parts.get(m[1], m[0]), pattern)
        if remove_text:
            name = name.replace(remove_text, "")
        if delete:
            at = position if delete_at is None else delete_at
            pos = min(at - 1, len(name)) if at else max(0, len(name) - delete)
            name = name[:pos] + name[pos + delete:]
        if insertion:
            pos = min(position - 1, len(name)) if position else len(name)
            name = name[:pos] + insertion + name[pos:]
        name = prefix + name + suffix
        if case:
            name = name.lower() if case == 1 else name.upper()
        ext = "." + new_extension.lstrip(".") if new_extension else src.suffix
        if extension:
            ext = ext.lower() if extension == 1 else ext.upper()
        changes[src] = src.with_name(check_name(check_name(name) + ext))
    if resolve:
        reserved = set()
        sources = {_key(src) for src in changes}
        for src, dest in changes.items():
            candidate, number = dest, 1
            while _key(candidate) in reserved or (os.path.lexists(candidate) and _key(candidate) not in sources):
                number += 1
                candidate = dest.with_name(f"{dest.stem} ({number}){dest.suffix}")
            reserved.add(_key(candidate))
            changes[src] = candidate
    return changes


def verify_plan(plan):
    if not plan:
        raise ValueError("没有可重命名的文件。")
    sources = {_key(src) for src in plan}
    targets = set()
    for src, dest in plan.items():
        check_name(dest.name)
        if src.parent != dest.parent or src.is_symlink() or not src.is_file():
            raise ValueError(f"文件不可改名或已移动\n{src}")
        key = _key(dest)
        if key in targets or (os.path.lexists(dest) and key not in sources):
            raise FileExistsError(f"文件名冲突，请调整规则\n{dest}")
        targets.add(key)


def fingerprint(path):
    s = path.stat()
    return s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns


def rename_files(plan):
    """Support name swaps, rollback on failure and keep a durable recovery map."""
    verify_plan(plan)
    changed = {a: b for a, b in plan.items() if str(a) != str(b)}
    if not changed:
        raise ValueError("没有文件需要改名。")
    token = uuid4().hex[:12]
    staging = {src: src.with_name(f".千千看图-{token}-{n}.tmp") for n, src in enumerate(changed)}
    log = next(iter(changed)).parent / f"改名记录-{token}.json"
    records = [dict(original=str(a), temporary=str(staging[a]), renamed=str(b),
                    identity=fingerprint(a)) for a, b in changed.items()]
    with log.open("x", encoding="utf8") as out:
        json.dump(records, out, ensure_ascii=False, indent=2)
        out.flush()
        os.fsync(out.fileno())
    staged, committed = [], []
    try:
        for src, tmp in staging.items():
            _move(src, tmp)
            staged.append(src)
        for src, dest in changed.items():
            _move(staging[src], dest)
            committed.append(src)
    except OSError as exc:
        failures = []
        for src in reversed(committed):
            try:
                _move(changed[src], staging[src])
            except OSError:
                failures.append(str(changed[src]))
        for src in reversed(staged):
            try:
                _move(staging[src], src)
            except OSError:
                failures.append(str(staging[src]))
        if failures:
            raise RuntimeError(f"部分文件未能还原，请查看 {log}\n" + "\n".join(failures)) from exc
        raise RuntimeError(f"改名失败，已回滚。\n{exc}") from exc
    return log


def orient_original(path, stamp):
    """Only EXIF orientation is applied. Retain the original file before publishing."""
    path = Path(path)
    if path.is_symlink() or path.stat().st_nlink != 1 or stamp != fingerprint(path):
        raise ValueError("文件已变更或为链接，请核对原件。")
    if not os.access(path, os.W_OK):
        raise PermissionError("文件只读，请改选另存。")
    formats = {".jpg": "JPEG", ".jpeg": "JPEG", ".png": "PNG", ".webp": "WEBP"}
    fmt = formats.get(path.suffix.lower())
    if not fmt:
        raise ValueError("只允许写回单帧 JPG、PNG、WebP。其他格式请另存。")
    with Image.open(path) as source:
        _check(source.size)
        if source.format != fmt or source.mode not in ("RGB", "RGBA", "L") or getattr(source, "n_frames", 1) != 1:
            raise ValueError("仅支持格式匹配的单帧 RGB、RGBA 或灰度图。")
        if source.getexif().get(274) not in EXIF_TRANSPOSE:
            return None
        rotated = ImageOps.exif_transpose(source)
        properties = {k: source.info[k] for k in ("icc_profile", "dpi") if k in source.info}
        if "transparency" in rotated.info:
            rotated = rotated.convert("RGBA")
        rotated.info.clear()
    staged = tempfile.NamedTemporaryFile(dir=path.parent, delete=False, prefix=".千千看图-", suffix=".part")
    scratch = Path(staged.name)
    try:
        with staged:
            rotated.save(staged, format=fmt, quality=96, lossless=True, **properties)
        with Image.open(scratch) as check:
            check.load()
            if (check.size != rotated.size or check.format != fmt
                    or check.getexif().get(274) in EXIF_TRANSPOSE):
                raise ValueError("转正结果校验失败，未写回。")
        if fingerprint(path) != stamp:
            raise ValueError("原件在处理时已变更，未写回。")
        backup = _unique(path.with_name(path.name + ".original.bak"))
        _move(path, backup)
        try:
            if fingerprint(backup) != stamp or backup.is_symlink():
                raise ValueError("处理时原件被替换，已取消写回。")
            _move(scratch, path)
        except (OSError, ValueError) as exc:
            try:
                _move(backup, path)
            except OSError as restore:
                raise OSError(f"原件暂存于 {backup}，还原失败，请检查目标文件。") from restore
            raise OSError("写回失败，原件已还原。") from exc
        return backup
    finally:
        scratch.unlink(missing_ok=True)


def _check(size, count=1):
    w, h = size
    if min(w, h) < 1 or max(w, h) > 65500 or w * h * count > MAX_PIXELS:
        raise ValueError("尺寸超限，请减小尺寸或分组处理。单边上限 65500，合成上限 6400 万像素。")


def _oriented(frame):
    # Convert the source colour space before dropping metadata, just like the viewer.
    return managed(ImageOps.exif_transpose(frame))[0]


def read_image(path):
    with open_image(path) as frame:
        _check(frame.size)
        return _oriented(frame)


def flatten(image, color="white"):
    bg = Image.new("RGB", image.size, color)
    bg.paste(image, mask=image.getchannel("A"))
    return bg


@dataclass
class Convert:
    fmt: str = ORIGINAL
    quality: int = 90
    max_kb: int = 0
    size_mode: int = 5
    width: int = 1920
    height: int = 1080
    percent: int = 100
    clockwise: int = 0
    mirror: int = 0
    mark: str = ""
    logo: str = ""
    anchor: int = 0
    opacity: int = 80
    mark_width: int = 25
    suffix: str = ""
    font: str = ""
    color: str = "#ffffff"
    preserve_animation: bool | None = None
    only_oriented: bool = False
    logo_scale: int | None = None

    def __post_init__(self):
        if self.preserve_animation is None:
            self.preserve_animation = self.fmt == ORIGINAL


def _target(path, source, opt):
    """Resolve the encoder for one input. Never mutate the shared batch options."""
    if opt.fmt != ORIGINAL:
        if opt.fmt not in FORMATS:
            raise ValueError(f"无法输出为 {opt.fmt}，请另选图片格式。")
        return opt, FORMATS[opt.fmt]
    fmt = source.format
    if fmt not in FORMATS:
        kind = fmt or path.suffix[1:].upper() or "未知格式"
        raise ValueError(f"不支持以原始格式 {kind} 另存，请选择 PNG、JPEG 等输出格式。")
    ext = path.suffix
    if ext.lower() != FORMATS[fmt] and ext.lower() not in ALIASES.get(fmt, ()):
        ext = FORMATS[fmt]
    return replace(opt, fmt=fmt), ext


def _stamp(opt):
    font = QFont()
    font.fromString(opt.font)
    metrics = QFontMetrics(font)
    bounds = metrics.boundingRect(opt.mark)
    w, h = max(1, bounds.width() + 6), max(1, metrics.height() + 6)
    _check((w, h))
    if abs(bounds.x()) > w:  # Qt offscreen platforms may have no font engine.
        return _basic_stamp(opt, max(8, metrics.height()))
    canvas = QImage(w, h, QImage.Format.Format_RGBA8888)
    canvas.fill(Qt.GlobalColor.transparent)
    painter = QPainter(canvas)
    try:
        painter.setFont(font)
        painter.setPen(QColor(opt.color))
        painter.drawText(3 - bounds.x(), 3 + metrics.ascent(), opt.mark)
    finally:
        painter.end()
    image = Image.frombytes("RGBA", (w, h), bytes(canvas.constBits()))
    if not image.getbbox():
        return _basic_stamp(opt, max(8, metrics.height()))
    return image


def _basic_stamp(opt, size):
    font_path = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts/msyh.ttc"
    font = ImageFont.truetype(str(font_path), size) if font_path.is_file() else ImageFont.load_default(size=size)
    x, y, r, b = font.getbbox(opt.mark, stroke_width=1)
    bounds = (max(1, r-x), max(1, b-y))
    _check(bounds)
    stamp = Image.new("RGBA", bounds)
    ImageDraw.Draw(stamp).text((-x, -y), opt.mark, font=font, fill=opt.color)
    return stamp


def transform(path, opt):
    """Static transform and preview. Animated export uses convert_one."""
    return _preview_image(path, opt)[0]


def _preview_image(path, opt):
    with open_image(path) as source:
        _check(source.size)
        if opt.only_oriented and source.getexif().get(274) not in EXIF_TRANSPOSE:
            raise ValueError("这张照片不需要按 EXIF 校正方向，导出时会跳过。")
        opt, _ = _target(Path(path), source, opt)
        if opt.preserve_animation and source.format == "PNG" and source.info.get("default_image"):
            source.seek(1)
        return _apply(_oriented(source), opt, {}), opt


def _apply(image, opt, cache, count=None):
    if opt.clockwise:
        image = image.rotate(-opt.clockwise, expand=True)
    if opt.mirror:
        image = (ImageOps.mirror if opt.mirror == 1 else ImageOps.flip)(image)
    w, h, m = opt.width, opt.height, opt.size_mode
    if m:
        if m == THUMBNAIL_MODE:
            # Round down like the editor, independently for each oriented frame.
            w, h = (max(1, i * 100 // max(image.size)) for i in image.size)
        elif m in (1, 2, 3, 5):
            x, y = w / image.width, h / image.height
            ratio = {1: min(x, y), 2: x, 3: y, 5: opt.percent / 100}[m]
            w, h = (max(1, round(i * ratio)) for i in image.size)
    else:
        w, h = image.size
    _check((w, h))
    if count is not None:
        from frames import frame_bounds
        frame_bounds((w, h), count)
    if m:
        if m == 6:
            image = ImageOps.fit(image, (w, h), Image.Resampling.LANCZOS)
        elif (w, h) != image.size:
            image = image.resize((w, h), resize_filter(image.size, (w, h)))
    if opt.mark or opt.logo:
        if image.size not in cache:
            if opt.logo:
                stamp = read_image(opt.logo)
            elif opt.font:
                stamp = _stamp(opt)
            else:
                stamp = _basic_stamp(opt, 96)
            if opt.logo and opt.logo_scale is not None:
                if not 1 <= opt.logo_scale <= 400:
                    raise ValueError("水印大小需在 1% 到 400% 之间。")
                ratio = opt.logo_scale / 100
            elif opt.font and not opt.logo:
                ratio = min(1, image.width * .95 / stamp.width, image.height * .85 / stamp.height)
            else:
                ratio = min(image.width * opt.mark_width / (100 * stamp.width),
                            image.height * 0.85 / stamp.height)
            target = tuple(max(1, round(a * ratio)) for a in stamp.size)
            _check(target)
            if target != stamp.size:
                stamp = stamp.resize(target, Image.Resampling.LANCZOS)
            stamp.putalpha(stamp.getchannel("A").point(lambda a: a * opt.opacity / 100))
            cache[image.size] = stamp
        stamp = cache[image.size]
        pad = 0 if opt.logo and opt.logo_scale is not None else min(image.size) // 40
        dx, dy = image.width - stamp.width, image.height - stamp.height
        image.alpha_composite(stamp, ((dx-pad, dx//2, pad)[opt.anchor % 3],
                                      (dy-pad, dy//2, pad)[opt.anchor // 3]))
    image.info.clear()
    return image


def _tiff_pages(source, opt, file, tick):
    """Stream independent page sizes through the same transform and verify the copy."""
    from PIL.TiffImagePlugin import AppendingTiffWriter

    count = source.n_frames
    sizes = []
    with AppendingTiffWriter(file) as writer:
        for i in range(count):
            if tick:
                tick("逐页处理", i, count)
            source.seek(i)
            _check(source.size)
            page = _apply(_oriented(source), opt, {})
            sizes.append(page.size)
            page.save(writer, format="TIFF")
            writer.newFrame()
    file.flush()
    file.seek(0)
    with Image.open(file) as result:
        if result.format != "TIFF" or result.n_frames != count:
            raise ValueError("多页 TIFF 输出页数不符。")
        for i, size in enumerate(sizes):
            if tick:
                tick("校验页面", i, count)
            result.seek(i)
            if result.size != size:
                raise ValueError(f"TIFF 第 {i + 1} 页尺寸不符。")
            result.load()


def convert_one(path, opt, folder, tick=None, notes=None):
    """Write one checked copy, or return None for a filtered-out EXIF orientation."""
    path = Path(path)
    with open_image(path) as source:
        _check(source.size)
        orientation = source.getexif().get(274)
        if opt.only_oriented and orientation not in EXIF_TRANSPOSE:
            return None
        opt, ext = _target(path, source, opt)
        filename = path.stem + opt.suffix + ext
        if not opt.preserve_animation or not getattr(source, "is_animated", False):
            image = _apply(_oriented(source), opt, {})

            def write_still(file):
                encode(image, opt, file)
                file.flush()
                file.seek(0)
                with Image.open(file) as check:
                    expected = (256, 256) if opt.fmt == "ICO" else image.size
                    if check.size != expected or check.format != opt.fmt:
                        raise ValueError("输出格式或尺寸与设置不符，已取消保存。")
                    if check.width * check.height <= 2_000_000:
                        check.load()
                    else:
                        check.verify()

            return export_file(folder, filename, write_still)
        if source.format == "TIFF" and opt.fmt == "TIFF":
            return export_file(folder, filename, lambda file: _tiff_pages(source, opt, file, tick))
        if source.format not in ("GIF", "PNG", "WEBP", "AVIF"):
            raise ValueError("多页文档不能直接保留动画，请改选仅首帧或使用多帧工具。")
    if opt.fmt not in ANIMATED_OUTPUTS:
        raise ValueError("保留动画时请选择 GIF、PNG（APNG）或 WebP。")
    if opt.max_kb:
        raise ValueError("动画不支持大小上限，请先选择不限制。")
    from frames import Animation

    def progress(label, index, total):
        if tick:
            tick(label, index, total)

    project = Animation(path, lambda i, n: progress("读取动画", i, n))
    count = len(project.frames)
    cache = {}
    for i, frame in enumerate(project.frames):
        progress("逐帧处理", i, count)
        image = frame.image
        if orientation in EXIF_TRANSPOSE:
            image = image.transpose(EXIF_TRANSPOSE[orientation])
        frame.image = _apply(image, opt, cache, count)
    project.size = project.frames[0].image.size

    def write(file):
        project.write(file, opt.fmt, lambda i, n: progress("编码并校验", i, n))
        progress("校验完成", 0, 1)

    output = export_file(folder, filename, write)
    if notes is not None:
        notes.extend(f"{path.name} · {line}" for line in project.warnings)
    return output


def encode(image, opt, file):
    fmt = opt.fmt
    if fmt == "PNG" and image.width * image.height <= 2_000_000:
        from images import encode as encode_still
        file.write(encode_still(image, "png"))
        return
    if fmt in ("JPEG", "BMP"):
        image = flatten(image)
    elif fmt == "ICO":
        image = ImageOps.pad(image, (256, 256), color=(0, 0, 0, 0))
    if opt.max_kb and fmt in ("JPEG", "WEBP"):
        low, high, best = 1, opt.quality, None
        while low <= high:
            mid = (low + high) // 2
            buf = io.BytesIO()
            image.save(buf, format=fmt, quality=mid)
            if buf.tell() > opt.max_kb * 1024:
                high = mid - 1
            else:
                low = mid + 1
                best = buf.getvalue()
        if best is None:
            raise ValueError(f"无法压到 {opt.max_kb} KB，请减小尺寸。")
        file.write(best)
    else:
        image.save(file, format=fmt, quality=opt.quality)


def make_pdf(paths, file, advance, paper=0, dpi=150, quality=92):
    from pypdf import PdfReader, PdfWriter

    writer = PdfWriter()
    writer.add_metadata({"/Creator": PRODUCT})
    for path in paths:
        img = read_image(path)
        if paper:
            size = (round(dpi * 210 / 25.4), round(dpi * 297 / 25.4))
            if paper == 2 or (paper == 3 and img.width > img.height):
                size = size[::-1]
            img = ImageOps.pad(img, size, method=Image.Resampling.LANCZOS)
        with io.BytesIO() as page:
            flatten(img).save(page, format="PDF", quality=quality, resolution=dpi)
            writer.add_page(PdfReader(page).pages[0])
        advance()
    writer.write(file)


def collage(paths, advance, cols=2, width=640, height=480, gap=12, bg="#ffffff",
            layout=0, fill=False):
    if not paths:
        raise ValueError("没有可拼接的图片。")
    cols = min(cols, len(paths))
    if layout == 0:
        rows = math.ceil(len(paths) / cols)
        bounds = (cols * (width + gap) + gap, rows * (height + gap) + gap)
        boxes = [(gap + (i % cols) * (width + gap), gap + (i // cols) * (height + gap),
                  width, height) for i in range(len(paths))]
    else:
        boxes, pos = [], gap
        for path in paths:
            with open_image(path) as im:
                w, h = im.size
                if im.getexif().get(274, 1) in (5, 6, 7, 8):
                    w, h = h, w
            if layout == 1:
                span = max(1, round(h * width / w))
                boxes.append((gap, pos, width, span))
            else:
                span = max(1, round(w * height / h))
                boxes.append((pos, gap, span, height))
            pos += span + gap
        bounds = (width + 2 * gap, pos) if layout == 1 else (pos, height + 2 * gap)
    _check(bounds)
    canvas = Image.new("RGB", bounds, bg)
    for path, (x, y, w, h) in zip(paths, boxes):
        image = (ImageOps.fit if fill else ImageOps.pad)(
            read_image(path), (w, h), method=Image.Resampling.LANCZOS)
        canvas.paste(image, (x, y), image.getchannel("A"))
        advance()
    return canvas


def make_gif(paths, file, advance, width=640, height=480, interval=500, loop=0, bg="#ffffff"):
    if len(paths) < 2:
        raise ValueError("请至少添加两张图片。")
    _check((width, height), len(paths))
    frames = []
    for path in paths:
        frame = ImageOps.pad(read_image(path), (width, height), method=Image.Resampling.LANCZOS)
        frames.append(flatten(frame, bg).quantize(colors=256))
        advance()
    frames[0].save(file, format="GIF", save_all=True, append_images=frames[1:],
                   duration=interval, loop=loop, disposal=2, optimize=False)


DOCUMENTS = {".pdf", ".ofd", ".ai"}
PRINT_LIMIT = 10000


@dataclass(frozen=True)
class PrintRule:
    pages: str = ""
    copies: int = 1
    subset: int = 0
    placement: PrintLayout | None = None


@dataclass(frozen=True)
class PrintLayout:
    lines: bool = False
    column_first: bool = False
    annots: bool = True
    auto_rotate: bool = False
    rotation: int = 0
    percent: int = 0  # 0 uses automatic fit. 100 prints at physical size.
    alignment: int = 4
    shift_x: int = 0
    shift_y: int = 0
    width_px: int = 0
    height_px: int = 0
    fill: bool = False
    custom_percent: bool = False


def print_sequence(total, rule):
    """One-based comma-separated page ranges; return zero-based page indices."""
    if not 1 <= total <= PRINT_LIMIT or not 1 <= rule.copies <= 999 or rule.subset not in (0, 1, 2):
        raise ValueError("文件页数、份数或页面子集超出范围。")
    expr = rule.pages.strip()
    if len(expr) > 2048:
        raise ValueError("页码表达式过长。")
    if not expr:
        pages = list(range(total))
    else:
        pages = []
        for part in expr.replace("，", ",").split(","):
            match = re.fullmatch(r"\s*([0-9]{1,6})(?:\s*-\s*([0-9]{1,6}))?\s*", part)
            if not match:
                raise ValueError("页码格式不正确，请输入 1,5-12 等页码组合。")
            start, end = int(match[1]), int(match[2] or match[1])
            if not 1 <= start <= end <= total:
                raise ValueError(f"页码应在 1 到 {total} 之间，范围须从小到大。")
            if len(pages) + end - start + 1 > PRINT_LIMIT:
                raise ValueError("指定的页码过多。")
            pages.extend(range(start - 1, end))
    if rule.subset:
        pages = [p for p in pages if p % 2 == rule.subset - 1]
    if not pages:
        raise ValueError("选定范围内没有符合奇偶条件的页面。")
    if len(pages) * rule.copies > PRINT_LIMIT:
        raise ValueError("文件份数与页数相乘超过 10000 页。")
    return pages * rule.copies


@contextmanager
def print_document(path, password=None):
    """Keep PDFium work on the caller's thread and release temporary OFD pages."""
    import pypdfium2 as pdfium
    import pypdfium2.raw as raw

    with ExitStack() as stack:
        source = path
        if path.suffix.lower() == ".ofd":
            import ofd
            folder = stack.enter_context(tempfile.TemporaryDirectory(prefix=OFD_PREFIX))
            source = Path(folder) / "打印.pdf"
            ofd.convert(str(path), str(source))
        try:
            doc = stack.enter_context(closing(pdfium.PdfDocument(source, password=password)))
        except pdfium.PdfiumError as exc:
            if exc.err_code == raw.FPDF_ERR_PASSWORD:
                raise PermissionError("请选中文件后输入正确的文档密码。") from exc
            if path.suffix.lower() == ".ai":
                raise ValueError("AI 文件必须包含兼容的 PDF 数据。") from exc
            raise ValueError("无法读取文档，请检查格式和文件完整性。") from exc
        if not raw.FPDF_GetDocPermissions(doc) & 4:
            raise PermissionError("文档未授予打印权限。")
        if not 1 <= len(doc) <= PRINT_LIMIT:
            raise ValueError("文档无页面或超过 10000 页。")
        yield doc


def _print_rotation(layout, w, h, width, height):
    angle = layout.rotation % 360
    w, h = _rotated_bounds(angle, w, h)
    if layout.auto_rotate and (w-h) * (width-height) < 0:
        angle = (angle + 90) % 360
    return angle


def _rotated_bounds(angle, w, h):
    if angle % 90 == 0:
        return (h, w) if angle % 180 else (w, h)
    a = math.radians(angle)
    c, s = abs(math.cos(a)), abs(math.sin(a))
    return w*c + h*s, h*c + w*s


def _image_dpi(frame):
    try:
        x, y = frame.info.get("dpi", (96, 96))
        if 1 <= float(x) <= 9600 and 1 <= float(y) <= 9600:
            return float(x), float(y)
    except (TypeError, ValueError, OverflowError):
        pass
    return 96, 96


def _print_stream(paths, width, height, first, stop, fill, rules, layout, dpi, passwords):
    offset = 0
    for path in paths:
        if offset >= stop:
            break
        path = Path(path)
        rule = rules.get(path, PrintRule())
        placement = rule.placement or layout
        if path.suffix.lower() not in DOCUMENTS:
            pages = print_sequence(1, rule)
            if offset + len(pages) > first:
                with open_image(path) as source:
                    _check(source.size)
                    dx, dy = _image_dpi(source)
                    frame = _oriented(source)
                    if source.getexif().get(274) in (5, 6, 7, 8):
                        dx, dy = dy, dx
                    image = qimage(frame)
                w, h = image.width() * dpi / dx, image.height() * dpi / dy
                angle = _print_rotation(placement, w, h, width, height)
                if angle:
                    _check(_rotated_bounds(angle, image.width(), image.height()))
                    image = image.transformed(QTransform().rotate(angle), Qt.SmoothTransformation)
                w, h = _rotated_bounds(angle, w, h)
                for _ in pages[max(0, first-offset):stop-offset]:
                    yield path.name, image, w, h, rule.placement, path, angle
            offset += len(pages)
            continue
        with print_document(path, passwords.get(path)) as doc:
            pages = print_sequence(len(doc), rule)
            for index in pages[max(0, first-offset):stop-offset]:
                with closing(doc[index]) as page:
                    w, h = page.get_size()
                    if not (0 < w < 1e7 and 0 < h < 1e7):
                        raise ValueError(f"{path.name} 第 {index+1} 页尺寸无效。")
                    angle = _print_rotation(placement, w, h, width, height)
                    w, h = _rotated_bounds(angle, w, h)
                    if placement.width_px and placement.height_px:
                        zoom = max(placement.width_px / w, placement.height_px / h)
                    elif placement.percent:
                        zoom = dpi / 72 * placement.percent / 100
                    else:
                        crop = placement.fill if rule.placement else fill
                        zoom = (max if crop else min)(width / w, height / h)
                    zoom = min(zoom, math.sqrt(16_000_000 / (w*h)), 16000 / max(w, h))
                    turn = angle if angle % 90 == 0 else 0
                    with closing(page.render(scale=zoom, rotation=turn, draw_annots=layout.annots)) as bmp:
                        rendered = qimage(bmp.to_pil())
                    if angle != turn:
                        rendered = rendered.transformed(QTransform().rotate(angle), Qt.SmoothTransformation)
                yield (f"{path.name} · {index + 1}", rendered, w * dpi / 72, h * dpi / 72,
                       rule.placement, path, angle)
            offset += len(pages)


def print_items(paths, width, height, first, stop, fill, rules=None, layout=None, passwords=None):
    """Yield print preview items in the order they will be laid out."""
    with closing(_print_stream(paths, width, height, first, stop, fill, rules or {},
                               layout or PrintLayout(), 72, passwords or {})) as items:
        for label, image, *_ in items:
            yield label, image


@dataclass(frozen=True)
class _PrintCell:
    path: Path
    clip: QRectF
    bounds: QRectF
    angle: int
    layout: PrintLayout


def print_pages(printer, paths, cols=1, rows=1, gap=3, fill=False, labels=False,
                rules=None, layout=None, passwords=None, *, proof_page=None, proof_cells=None):
    if not paths or min(cols, rows) < 1:
        raise ValueError("请先添加文件，并检查行列数。")
    layout = layout or PrintLayout()
    per_page = cols * rows
    first = max(1, printer.fromPage())
    last = printer.toPage() or 2**31-1
    if proof_page is not None:
        if proof_page < 1:
            raise ValueError("预览页码应从 1 开始。")
        first = last = proof_page
    if first > last:
        raise ValueError("页码超出范围。")
    painter = QPainter()
    try:
        dpi = printer.resolution()
        gutter = gap * dpi / 25.4
        page = printer.pageLayout().paintRectPixels(dpi)
        if proof_page is not None:
            # Match the output device geometry, but paint a single sheet into memory.
            paper = printer.pageLayout().fullRectPixels(dpi)
            ratio = min(1., 1024 / max(1, paper.width(), paper.height()))
            proof = QImage(round(paper.width()*ratio), round(paper.height()*ratio),
                           QImage.Format.Format_RGB32)
            proof.fill(Qt.white)
        w = (page.width() - gutter * (cols - 1)) / cols
        h = (page.height() - gutter * (rows - 1)) / rows
        caption = dpi / 5 if labels else 0
        if w < 1 or h <= caption + 1:
            raise ValueError("图片间距过大，请减少行列或间距。")
        items = _print_stream(paths, w, h-caption, (first-1)*per_page, last*per_page, fill,
                              rules or {}, layout, dpi, passwords or {})
        with closing(items):
            count = 0
            for count, (label, image, native_w, native_h, override, path, angle) in enumerate(items, 1):
                # begin() creates the first sheet and may truncate a PDF destination.
                if count == 1:
                    printer.setCreator(PRODUCT)
                    if not painter.begin(printer if proof_page is None else proof):
                        raise OSError("无法打开打印设备。")
                    if proof_page is not None:
                        painter.scale(ratio, ratio)
                        painter.translate(page.x(), page.y())
                        font = painter.font()
                        font.setPixelSize(max(1, round(dpi / 8)))
                        painter.setFont(font)
                    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
                if count > PRINT_LIMIT:
                    raise ValueError("打印任务超过 10000 页，请分批处理。")
                i = (count-1) % per_page
                if count > 1 and i == 0 and not printer.newPage():
                    raise OSError("无法创建下一页。")
                if layout.lines and i == 0:
                    painter.save()
                    painter.setPen(QPen(QColor("#747474"), max(1., dpi / 200), Qt.PenStyle.DashLine))
                    for col in range(1, cols):
                        px = round(col * (w + gutter) - gutter / 2)
                        painter.drawLine(px, 0, px, page.height())
                    for row in range(1, rows):
                        py = round(row * (h + gutter) - gutter / 2)
                        painter.drawLine(0, py, page.width(), py)
                    painter.restore()
                col, row = divmod(i, rows) if layout.column_first else (i % cols, i // cols)
                x, y = col * (w + gutter), row * (h + gutter)
                placement = override or layout
                if placement.width_px and placement.height_px:
                    rw, rh = placement.width_px, placement.height_px
                elif placement.percent:
                    rw, rh = native_w * placement.percent / 100, native_h * placement.percent / 100
                else:
                    crop = override.fill if override else fill
                    scale = (max if crop else min)(w / image.width(), (h-caption) / image.height())
                    rw, rh = image.width() * scale, image.height() * scale
                painter.save()
                painter.setClipRect(QRectF(x, y, w, h-caption))
                if printer.colorMode() == QPrinter.ColorMode.GrayScale:
                    if image.hasAlphaChannel():
                        # Grayscale8 drops alpha. Composite transparent corners against the paper first.
                        white = QImage(image.size(), QImage.Format_RGB32)
                        white.fill(Qt.white)
                        with QPainter(white) as backing:
                            backing.drawImage(0, 0, image)
                        image = white
                    image = image.convertToFormat(QImage.Format.Format_Grayscale8)
                alignment = placement.alignment
                dx = (w-rw) * (1 - (alignment % 3) / 2)
                dy = (h-caption-rh) * (1 - (alignment // 3) / 2)
                dx += w * placement.shift_x / 100
                dy += (h-caption) * placement.shift_y / 100
                bounds = QRectF(x+dx, y+dy, rw, rh)
                painter.drawImage(bounds, image)
                if proof_page is not None and proof_cells is not None:
                    # Keep the actual device coordinates, including its non-printable margins.
                    clip = QRectF(x, y, w, h-caption).translated(page.x(), page.y())
                    proof_cells.append(_PrintCell(path, clip, bounds.translated(page.x(), page.y()),
                                                  angle, placement))
                painter.restore()
                if labels:
                    painter.drawText(QRectF(x, y+h-caption, w, caption), Qt.AlignmentFlag.AlignCenter, label)
            if not count:
                raise ValueError("指定的页码范围内没有内容。")
    finally:
        if painter.isActive():
            painter.end()
    if proof_page is not None:
        return proof


class _PrintProof(QLabel):
    """Interact with the same clipped rectangles used to draw the printed sheet."""
    selected = Signal(object)
    changed = Signal(object, object)

    def __init__(self):
        super().__init__()
        self.setFocusPolicy(Qt.StrongFocus)
        self.setAccessibleName("打印排版预览")
        self.setMouseTracking(True)
        self.setToolTip("拖动移位，拖右下角或滚轮缩放，按住 Ctrl 滚动旋转 90°。方向键微调，Esc 取消拖动。")
        self.active = self.gesture = None
        self.cells = []

    def invalidate(self):
        self.cells = []
        self.gesture = None
        self.unsetCursor()
        self.update()

    def set_sheet(self, sheet, size, cells, active):
        self.setPixmap(QPixmap.fromImage(sheet).scaled(
            self.contentsRect().size(), Qt.KeepAspectRatio, Qt.SmoothTransformation))
        pix = self.pixmap()
        origin = self.contentsRect().center() - pix.rect().center()
        self.transform = QTransform().translate(origin.x(), origin.y()).scale(
            pix.width() / size.width(), pix.height() / size.height())
        self.cells, self.active = cells, active
        self.update()

    def hit(self, pos):
        for cell in self.cells:
            if self.transform.mapRect(cell.clip).contains(pos):
                return cell

    def _handle(self, cell):
        bounds = self.transform.mapRect(cell.bounds.intersected(cell.clip))
        if min(bounds.width(), bounds.height()) < 15:
            return QRectF()
        return QRectF(bounds.right()-9, bounds.bottom()-9, 10, 10)

    def _scaled(self, cell, factor):
        w, h = cell.bounds.width(), cell.bounds.height()
        factor = max(1 / min(w, h), min(factor, 65500 / max(w, h)))
        return replace(cell.layout, percent=0, custom_percent=False, fill=False,
                       width_px=min(65500, round(w*factor)), height_px=min(65500, round(h*factor)))

    def rotate(self, cell, step):
        src = cell.layout
        self.changed.emit(cell.path, replace(src, rotation=(cell.angle+step) % 360,
                                           auto_rotate=False, width_px=src.height_px, height_px=src.width_px))

    def wheelEvent(self, event):
        cell = self.hit(event.position())
        delta = event.angleDelta().y()
        if not cell or not delta or self.gesture:
            event.ignore()
            return
        step = 1 if delta > 0 else -1
        self.selected.emit(cell.path)
        if event.modifiers() & Qt.ControlModifier:
            self.rotate(cell, 90*step)
        else:
            self.changed.emit(cell.path, self._scaled(cell, 1.1**step))
        event.accept()

    def mousePressEvent(self, event):
        if event.button() != Qt.LeftButton:
            return
        pos = event.position()
        cell = self.hit(pos)
        if cell:
            self.selected.emit(cell.path)
            resize = self._handle(cell).contains(pos)
            self.gesture = cell, pos, resize, cell.layout, cell.bounds
            self.setCursor(Qt.SizeFDiagCursor if resize else Qt.ClosedHandCursor)
            self.update()

    def mouseMoveEvent(self, event):
        pos = event.position()
        if not self.gesture:
            cell = self.hit(pos)
            self.setCursor(Qt.SizeFDiagCursor if cell and self._handle(cell).contains(pos)
                           else Qt.OpenHandCursor if cell else Qt.ArrowCursor)
            return
        cell, start, resize, _, _ = self.gesture
        bounds, src = QRectF(cell.bounds), cell.layout
        dx = (pos.x()-start.x()) / self.transform.m11()
        dy = (pos.y()-start.y()) / self.transform.m22()
        w, h = cell.clip.width(), cell.clip.height()
        if (pos-start).manhattanLength() < 2:
            item = src
        elif resize:
            # The opposite corner remains stationary. Respect the selected alignment.
            factor = 1 + (dx*bounds.width() + dy*bounds.height()) / (
                bounds.width()**2 + bounds.height()**2)
            item = self._scaled(cell, factor)
            dx = (item.width_px - bounds.width()) * (1 - src.alignment%3 / 2)
            dy = (item.height_px - bounds.height()) * (1 - src.alignment//3 / 2)
            item = replace(item, shift_x=max(-100, min(100, round(src.shift_x+100*dx/w))),
                           shift_y=max(-100, min(100, round(src.shift_y+100*dy/h))))
            bounds.translate((item.shift_x-src.shift_x)*w/100-dx, (item.shift_y-src.shift_y)*h/100-dy)
            bounds.setWidth(item.width_px)
            bounds.setHeight(item.height_px)
        else:
            # Leave a portion visible so an image can always be dragged back.
            def shift(value, delta, side, start, end, lower, upper):
                margin = min(side, end-start) * .08
                low = math.ceil(value + (lower+margin-end)*100/side)
                high = math.floor(value + (upper-margin-start)*100/side)
                return max(-100, min(100, max(low, min(high, round(value+delta*100/side)))))

            item = replace(src, shift_x=shift(src.shift_x, dx, w, bounds.left(), bounds.right(),
                                              cell.clip.left(), cell.clip.right()),
                           shift_y=shift(src.shift_y, dy, h, bounds.top(), bounds.bottom(),
                                         cell.clip.top(), cell.clip.bottom()))
            bounds.translate((item.shift_x-src.shift_x)*w/100, (item.shift_y-src.shift_y)*h/100)
        self.gesture = cell, start, resize, item, bounds
        self.update()

    def mouseReleaseEvent(self, event):
        if self.gesture and event.button() == Qt.LeftButton:
            self.mouseMoveEvent(event)
            cell, _, _, item, _ = self.gesture
            self.gesture = None
            self.unsetCursor()
            self.update()
            if item != cell.layout:
                self.changed.emit(cell.path, item)

    def keyPressEvent(self, event):
        if self.gesture and event.key() == Qt.Key_Escape:
            self.gesture = None
            self.unsetCursor()
            self.update()
            return
        cell = next((c for c in self.cells if c.path == self.active), None)
        move = {Qt.Key_Left: (-1, 0), Qt.Key_Right: (1, 0), Qt.Key_Up: (0, -1), Qt.Key_Down: (0, 1)}
        if cell and not self.gesture and event.key() in move:
            x, y = move[event.key()]
            src = cell.layout
            self.changed.emit(cell.path, replace(src,
                              shift_x=max(-100, min(100, src.shift_x+x)),
                              shift_y=max(-100, min(100, src.shift_y+y))))
            return
        super().keyPressEvent(event)

    def paintEvent(self, event):
        super().paintEvent(event)
        if not self.cells or not self.active:
            return
        with QPainter(self) as painter:
            for cell in self.cells:
                if cell.path != self.active:
                    continue
                clip = self.transform.mapRect(cell.clip)
                painter.setPen(QPen(QColor("#4f91cc"), 1, Qt.DashLine))
                painter.drawRect(clip)
                target = cell.bounds
                if self.gesture and self.gesture[0] is cell:
                    target = self.gesture[4]
                    # Reuse the on-screen pixels while dragging, and render from source on release.
                    if target != cell.bounds:
                        painter.save()
                        painter.setClipRect(clip)
                        painter.fillRect(clip, Qt.white)
                        pix = self.pixmap()
                        source = self.transform.mapRect(cell.bounds.intersected(cell.clip))
                        source.translate(-self.transform.dx(), -self.transform.dy())
                        visible = cell.bounds.intersected(cell.clip)
                        scale = target.width() / cell.bounds.width()
                        ghost = QRectF(target.x() + (visible.x()-cell.bounds.x())*scale,
                                       target.y() + (visible.y()-cell.bounds.y())*scale,
                                       visible.width()*scale, visible.height()*scale)
                        painter.drawPixmap(self.transform.mapRect(ghost), pix, source)
                        painter.restore()
                painter.setPen(QPen(QColor("#146ac5"), 1.5))
                painter.drawRect(self.transform.mapRect(target.intersected(cell.clip)))
                painter.fillRect(self._handle(replace(cell, bounds=target)), QColor("#146ac5"))


class _Cancelled(Exception):
    pass


class _Export(QThread):
    progress = Signal(int)
    detail = Signal(str)

    def __init__(self, parent, mode, paths, folder, options):
        super().__init__(parent)
        self.mode, self.paths, self.folder, self.options = mode, paths, folder, options
        self.outputs, self.errors = [], []
        self.changed_originals = set()
        self.notes = []
        self.skipped = 0
        self.done = 0
        self.cancelled = False

    def check(self):
        if self.isInterruptionRequested():
            raise _Cancelled()

    def advance(self):
        self.done += 1
        self.progress.emit(self.done)
        self.check()

    def animation_tick(self, label, index, total):
        self.check()
        if index == total - 1 or not index % max(1, total // 40):
            self.detail.emit(f"文件 {self.done+1}/{len(self.paths)}  ·  {label}  {index+1}/{total}")

    def run(self):
        try:
            self.check()
            opt = self.options
            if self.mode in ("convert", "orient"):
                for path in self.paths:
                    try:
                        if self.mode == "orient" and isinstance(opt, dict):
                            self.detail.emit(f"备份并转正 {self.done+1}/{len(self.paths)}")
                            output = orient_original(path, opt[path])
                            if output:
                                self.changed_originals.add(path)
                        else:
                            if opt.preserve_animation:
                                self.detail.emit(f"正在处理文件 {self.done+1}/{len(self.paths)}")
                            output = convert_one(path, opt, self.folder, self.animation_tick, self.notes)
                        if output:
                            self.outputs.append(output)
                        else:
                            self.skipped += 1
                    except _Cancelled:
                        raise
                    except Exception as exc:
                        self.errors.append(f"{path.name} · {exc}")
                    self.advance()
            else:
                name, options = opt

                def save(file):
                    if self.mode == "pdf":
                        make_pdf(self.paths, file, self.advance, **options)
                    elif self.mode == "gif":
                        make_gif(self.paths, file, self.advance, **options)
                    else:
                        result = collage(self.paths, self.advance, **options)
                        result.save(file, format="JPEG" if name.endswith(".jpg") else "PNG", quality=95)
                    self.check()
                self.outputs.append(export_file(self.folder, name, save))
        except _Cancelled:
            self.cancelled = True
        except Exception as exc:
            self.errors.append(str(exc))


def _spin(value, minimum=1, maximum=65500, suffix=""):
    s = QSpinBox()
    s.setRange(minimum, maximum)
    s.setValue(value)
    s.setSuffix(suffix)
    return s


def _combo(items):
    c = QComboBox()
    c.addItems(list(items))
    return c


def _button(title, slot):
    b = QPushButton(title)
    b.setAutoDefault(False)
    b.clicked.connect(slot)
    return b


def _line(*items):
    layout = QHBoxLayout()
    layout.setSpacing(6)
    for item in items:
        if item is None:
            layout.addStretch()
        else:
            layout.addWidget(QLabel(item) if isinstance(item, str) else item)
    return layout


def _hint(value):
    label = QLabel(value)
    label.setWordWrap(True)
    label.setProperty("helpText", True)
    label.setStyleSheet("font-size:12px;background:transparent;")
    return label


def _message(parent, exc):
    box = QMessageBox(parent)
    box.setWindowTitle("批量工具")
    box.setIcon(QMessageBox.Icon.Warning)
    box.setTextFormat(Qt.TextFormat.PlainText)
    lines = str(exc).splitlines()
    box.setText("\n".join(lines[:6]))
    if len(lines) > 6:
        box.setDetailedText(str(exc))
    box.exec()


class _OptionsStack(QStackedWidget):
    """Avoid blank, scrollable space reserved for other batch modes."""
    def heightForWidth(self, width):
        current = self.currentWidget()
        return current.heightForWidth(width) if current else -1

    def sizeHint(self):
        current = self.currentWidget()
        return current.sizeHint() if current else super().sizeHint()


class BatchDialog(QDialog):
    """Output copies by default. Explicit rename and EXIF writeback require confirmation."""
    def __init__(self, paths, parent=None, mode="convert"):
        super().__init__(parent)
        self.classic = getattr(parent, "config", {}).get("classic", False)
        if self.classic:
            from editor import classic_dialog
            classic_dialog(self)
        else:
            self.setStyleSheet('QLabel[helpText="true"] {color:#a5b1c4;}')
        self.preview_color = QColor("#146653" if self.classic else "#61d1b2")
        self.conflict_color = QColor("#ad2417" if self.classic else "#ff9086")
        self._text_page = mode == "text"
        self._logo_page = mode == "watermark"
        self._focus_watermark = self._logo_page or mode == "text"
        if self._focus_watermark:
            mode = "convert"
        self.setWindowTitle("批量工具")
        self.setAcceptDrops(True)
        screen = self.screen().availableGeometry()
        self.resize(min(950, screen.width()-40), min(680, screen.height()-60))
        self.renamed = {}
        self.changed_originals = set()
        self._undo = []
        self.print_rules = {}
        self.print_passwords = {}
        self._count_cache = {}
        self._print_counts = {}
        self._print_errors = {}
        self._resize_sync = False
        self._auto_pixels = False
        self._job = None
        self._paths = []
        self._temp_root = Path(tempfile.gettempdir()).resolve()
        ofd_cache = getattr(getattr(parent, "temp_ofd", None), "name", None)
        self._ofd_cache = Path(ofd_cache).resolve() if ofd_cache else None
        self._outputs = []
        self._color = "#ffffff"
        self._ink = "#ffffff"
        self._font = QFont("Microsoft YaHei UI", 32)
        self._descending = False
        self._modes = list(MODES)
        root = QVBoxLayout(self)
        root.setContentsMargins(18, 16, 18, 16)
        root.setSpacing(12)
        self.body = QWidget()
        main = QVBoxLayout(self.body)
        main.setContentsMargins(0, 0, 0, 0)
        main.setSpacing(12)
        root.addWidget(self.body, 1)
        self.action = _combo(MODES.values())
        if self._logo_page:
            self.action.setItemText(self._modes.index("convert"), "批量添加水印")
        self.action.setMinimumWidth(178)
        self.action.setCurrentIndex(self._modes.index(mode if isinstance(mode, str) else "convert"))
        self.undo = _button("撤销改名", self._undo_rename)
        self.undo.hide()
        self.total = QLabel()
        self.add_button = _button("添加图片", self._open)
        self.thumbnails = _button("缩略图", self._toggle_thumbnails)
        self.thumbnails.setCheckable(True)
        self.thumbnails.setChecked(self._logo_page or self._text_page)
        self.thumb_timer = QTimer(self)
        self.thumb_timer.setSingleShot(True)
        self.thumb_timer.timeout.connect(self._load_thumbnails)
        main.addLayout(_line(self.action, self.total, None, self.undo,
                             self.thumbnails, self.add_button,
                             _button("添加文件夹", self._open_folder)))
        content = self.content = QHBoxLayout()
        content.setSpacing(18)
        main.addLayout(content, 1)
        files = QVBoxLayout()
        content.addLayout(files, 5)
        self.table = QTableWidget(0, 2)
        self.table.setHorizontalHeaderLabels(["文件名", "所在文件夹"])
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.table.verticalHeader().setDefaultSectionSize(31)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setAlternatingRowColors(True)
        self.table.setShowGrid(False)
        self.table.itemDoubleClicked.connect(self._edit_print_row)
        self.table.cellClicked.connect(self._pick_print_row)
        self.table.horizontalHeader().sectionClicked.connect(
            lambda col: self._sort() if col == 0 and self.mode == "rename" else None)
        self.table.verticalScrollBar().valueChanged.connect(self._queue_thumbnails)
        self.file_panel = QStackedWidget()
        self.file_panel.addWidget(self.table)
        files.addWidget(self.file_panel)
        self._build_proof()
        self.print_bar = QWidget()
        self.proof_toggle = _button("打印预览", self._toggle_proof)
        self.proof_tools = (_button("左转 90°", lambda: self._turn_proof(-90)),
                            _button("右转 90°", lambda: self._turn_proof(90)),
                            _button("居中", self._center_proof))
        controls = _line(self.proof_toggle, *self.proof_tools, _button("全选", self.table.selectAll),
                         _button("修改所选", self._edit_print_row),
                         _button("批量设置", lambda: self._edit_print_row(every=True)),
                         _button("文档密码", self._print_password))
        controls.setContentsMargins(0, 2, 0, 2)
        self.print_bar.setLayout(controls)
        files.addWidget(self.print_bar)
        self.print_info = _hint("")
        files.addWidget(self.print_info)
        self.sort_btn = _button("名称 ↑", self._sort)
        self.move_first = _button("置顶", lambda: self._move_row(-len(self._paths)))
        self.move_last = _button("置底", lambda: self._move_row(len(self._paths)))
        self.row_bar = QWidget()
        row_controls = _line(self.move_first, _button("上移", lambda: self._move_row(-1)),
                              _button("下移", lambda: self._move_row(1)),
                              self.move_last, self.sort_btn,
                              _button("移除", self._remove),
                              _button("清空", self._clear))
        row_controls.setContentsMargins(0, 0, 0, 0)
        self.row_bar.setLayout(row_controls)
        files.addWidget(self.row_bar)
        right = QVBoxLayout()
        content.addLayout(right, 4)
        self.pages = _OptionsStack()
        self.pages.setMinimumWidth(365)
        panel = self.options_scroll = QScrollArea()
        panel.setFrameShape(QScrollArea.Shape.NoFrame)
        panel.setWidgetResizable(True)
        panel.setMinimumWidth(387)
        panel.setWidget(self.pages)
        right.addWidget(panel, 1)
        for key in self._modes:
            widget = QWidget()
            form = QFormLayout(widget)
            form.setContentsMargins(0, 0, 0, 0)
            form.setVerticalSpacing(9)
            form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
            getattr(self, "_build_" + key)(form)
            self.pages.addWidget(widget)
        self.bg_color = _button("背景色", self._set_color)
        self._refresh_color()
        self.preview = _button("预览所选图片", self._preview)
        right.addLayout(_line(self.bg_color, self.preview, None))

        self.output = QWidget()
        self.folder = QLineEdit()
        self.folder.setPlaceholderText("选择导出目录，重名时自动加序号")
        self.browse = _button("浏览…", self._browse)
        self.filename = QLineEdit()
        self.filename.setMaxLength(120)
        self.filename.setPlaceholderText("输出文件名")
        self.filename.setMaximumWidth(180)
        out = _line("保存至", self.folder, self.browse, self.filename)
        out.setContentsMargins(0, 0, 0, 0)
        self.output.setLayout(out)
        main.addWidget(self.output)
        self.progress = QProgressBar()
        self.progress.hide()
        root.addWidget(self.progress)
        self.status = _hint("可拖入图片和文件夹。")
        self.show_dir = _button("打开输出目录", self._reveal)
        self.show_dir.hide()
        self.close_btn = _button("关闭", self.reject)
        self.submit = _button("开始处理", self._execute)
        self.submit.setStyleSheet("QPushButton {background:#61d1b2;color:#12231f;border:0;"
                                  "padding:8px 22px;border-radius:6px;font-weight:bold}"
                                  "QPushButton:disabled {background:#40524e;color:#afbfbd}")
        if self.classic:
            self.submit.setStyleSheet("QPushButton {background:#146ac5;color:white;border:0;"
                                      "padding:8px 22px;border-radius:5px;font-weight:bold}"
                                      "QPushButton:hover {background:#115ba9;}"
                                      "QPushButton:disabled {background:#e2e9f1;color:#647384;}")
        root.addLayout(_line(self.status, None, self.show_dir, self.close_btn, self.submit))
        self.action.currentIndexChanged.connect(self._switch)
        self._add(paths)
        if self.classic and self.mode == "convert" and not self._focus_watermark and len(self._paths) == 1:
            self.thumbnails.setChecked(True)
            self._auto_pixels = True
        if mode == "print" and not any(path.suffix.lower() in DOCUMENTS for path in self._paths):
            self.print_color.setCurrentIndex(1)
        self._switch()

    def showEvent(self, event):
        super().showEvent(event)
        self._queue_thumbnails()
        self._queue_proof()
        if self._focus_watermark:
            self._focus_watermark = False
            self.options_scroll.ensureWidgetVisible(self.mark)
            self.mark.setFocus()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._queue_thumbnails()
        self._queue_proof()

    def _toggle_thumbnails(self):
        enabled = self.thumbnails.isChecked() and self.mode in ("convert", "orient")
        self.thumbnails.setText("列表" if enabled else "缩略图")
        self.table.setIconSize(QSize(88, 72) if enabled else QSize(16, 16))
        self.table.verticalHeader().setDefaultSectionSize(82 if enabled else 31)
        if self.table.columnCount() >= 2:
            self.table.setColumnHidden(1, enabled)
        for i in getattr(self, "_loaded_rows", set()):
            if i < self.table.rowCount():
                self.table.item(i, 0).setIcon(QIcon())
        self._loaded_rows = set()
        self._queue_thumbnails()

    def _queue_thumbnails(self):
        if self.isVisible() and self.thumbnails.isChecked() and self.mode in ("convert", "orient"):
            self.thumb_timer.start(50)

    def _load_thumbnails(self):
        if self.mode not in ("convert", "orient") or not self.thumbnails.isChecked():
            return
        first = max(0, self.table.rowAt(0))
        visible = set(range(first, min(len(self._paths), first + self.table.viewport().height() // 82 + 2)))
        for i in self._loaded_rows - visible:
            self.table.item(i, 0).setIcon(QIcon())
        self._loaded_rows &= visible
        pending = sorted(visible - self._loaded_rows)
        for i in pending[:2]:
            item = self.table.item(i, 0)
            try:
                with open_image(self._paths[i]) as img:
                    _check(img.size)
                    size = img.size
                    img.thumbnail((72, 72))
                    if self._auto_pixels and len(self._paths) == 1 and self.mode == "convert":
                        if img.getexif().get(274) in (5, 6, 7, 8):
                            size = size[::-1]
                        self._set_pixel_size(*size)
                    thumb = _oriented(img)
                    item.setIcon(QIcon(QPixmap.fromImage(qimage(thumb))))
            except Exception as exc:
                item.setToolTip(f"{self._paths[i]}\n无法预览图片 · {exc}")
            self._loaded_rows.add(i)
        if len(pending) > 2:
            self.thumb_timer.start(20)

    def _build_proof(self):
        self.proof_timer = QTimer(self)
        self.proof_timer.setSingleShot(True)
        self.proof_timer.timeout.connect(self._paint_proof)
        pane = QWidget()
        box = QVBoxLayout(pane)
        box.setContentsMargins(0, 0, 0, 0)
        self._proof_picking = False
        self.proof = _PrintProof()
        self.proof.selected.connect(self._select_proof)
        self.proof.changed.connect(self._edit_proof)
        self.proof.setTextFormat(Qt.PlainText)
        self.proof.setWordWrap(True)
        self.proof.setAlignment(Qt.AlignCenter)
        self.proof.setStyleSheet("background:#e8edf4;color:#465773;padding:6px;")
        self.proof.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Ignored)
        sheet = QHBoxLayout()
        self.proof_files = QListWidget()
        self.proof_files.setAccessibleName("打印文件")
        self.proof_files.setFixedWidth(112)
        self.proof_files.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.proof_files.setTextElideMode(Qt.ElideMiddle)
        self.proof_files.setUniformItemSizes(True)
        self.proof_files.setSpacing(2)
        self.proof_files.setStyleSheet("QListWidget::item{padding:5px 1px}"
                                       "QListWidget::item:selected{background:#2169bc;color:white}")
        self.proof_files.currentRowChanged.connect(self._select_proof_row)
        sheet.addWidget(self.proof_files)
        sheet.addWidget(self.proof, 1)
        box.addLayout(sheet, 1)
        self.proof_page = QSlider(Qt.Horizontal)
        self.proof_page.setRange(1, 1)
        self.proof_page.setAccessibleName("预览页码")
        self.proof_page.valueChanged.connect(self._queue_proof)
        self.proof_label = QLabel()
        self.proof_label.setAlignment(Qt.AlignCenter)
        self.proof_label.setMinimumWidth(self.proof_label.fontMetrics().horizontalAdvance("第 10000 / 10000 页")+4)
        box.addLayout(_line(_button("上一页", lambda: self.proof_page.setValue(self.proof_page.value()-1)),
                            self.proof_page, self.proof_label,
                            _button("下一页", lambda: self.proof_page.setValue(self.proof_page.value()+1))))
        self.file_panel.addWidget(pane)

    def _toggle_proof(self):
        self._set_proof(self.file_panel.currentIndex() == 0)

    def _set_proof(self, visible):
        self.file_panel.setCurrentIndex(int(visible))
        self.proof_toggle.setText("打印列表" if visible else "打印预览")
        self.row_bar.setVisible(not visible)
        for button in self.print_bar.findChildren(QPushButton):
            if button in self.proof_tools:
                button.setVisible(visible)
            elif button is not self.proof_toggle:
                button.setVisible(not visible)
        self._queue_proof()

    def _select_proof_row(self, row):
        if 0 <= row < len(self._paths):
            target = self.print_target.findData(str(self._paths[row]))
            if target < 1:
                return
            if target == self.print_target.currentIndex():
                self._locate_target()
            else:
                self.print_target.setCurrentIndex(target)

    def _select_proof(self, path):
        target = self.print_target.findData(str(path))
        if target > 0:
            # A later page of the same file must stay visible during a gesture.
            self._proof_picking = True
            try:
                self.print_target.setCurrentIndex(target)
            finally:
                self._proof_picking = False

    def _edit_proof(self, path, placement):
        if path != self._target_path() or path not in self._paths:
            return
        self.print_rules[path] = replace(self.print_rules.get(path, PrintRule()), placement=placement)
        self._proof_picking = True
        try:
            self._target_changed()
        finally:
            self._proof_picking = False
        self._paint_proof()

    def _turn_proof(self, direction):
        cell = next((c for c in self.proof.cells if c.path == self._target_path()), None)
        if cell:
            self.proof.rotate(cell, direction)
        else:
            angle = (self.print_angle.value()+direction) % 360
            self.print_auto.setChecked(False)
            self.print_angle.setValue(angle if angle <= 180 else angle-360)
            if self.print_scale.currentIndex() == 3:
                width, height = self.print_width.value(), self.print_height.value()
                self.print_width.setValue(height)
                self.print_height.setValue(width)

    def _center_proof(self):
        self.print_align.setCurrentIndex(4)
        self.shift_x.setValue(0)
        self.shift_y.setValue(0)

    def _queue_proof(self):
        self.proof.invalidate()
        if self.isVisible() and self.mode == "print" and self.file_panel.currentIndex() == 1:
            self.proof_timer.start(120)

    def _paint_proof(self):
        self.proof_timer.stop()
        self.proof.invalidate()
        if self.mode != "print" or self.file_panel.currentIndex() != 1:
            return
        n = self.proof_page.value()
        self.proof_label.setText(f"第 {n} / {self.proof_page.maximum()} 页")
        if not self._paths or not self.submit.isEnabled():
            self.proof.setText(self.print_info.text() or "请先添加图片或文档")
            return
        try:
            device = QPrinter(QPrinter.HighResolution)
            device.setOutputFormat(QPrinter.PdfFormat)
            self._apply_print_options(device)
            cells = []
            paper = self._render_pages(device, proof_page=n, proof_cells=cells)
            size = device.pageLayout().fullRectPixels(device.resolution()).size()
            if self._target_path() and not any(c.path == self._target_path() for c in cells):
                self._select_proof(cells[0].path)
            self.proof.set_sheet(paper, size, cells, self._target_path())
        except Exception as exc:
            self.proof.setText(f"预览失败，请检查设置。\n{exc}")

    def _build_convert(self, form):
        self.format = _combo([ORIGINAL, *FORMATS])
        self.preserve_animation = QCheckBox("保留动画时序或多页 TIFF，逐帧处理")
        self.preserve_animation.setChecked(True)
        self._frames_explicit = False
        self.animation_hint = _hint("")
        self.only_oriented = QCheckBox("仅另存需按 EXIF 校正方向的图片")
        self.quality = _spin(90, 1, 100, "%")
        self.max_kb = _spin(0, 0, 999999, " KB")
        self.max_kb.setSpecialValueText("不限制")
        self.size_mode = _combo(SIZES)
        self.size_mode.setCurrentIndex(5)
        self.width_px, self.height_px = _spin(1920), _spin(1080)
        self.preset = _combo(["选择常用尺寸并等比缩放"] + [f"{w} × {h}" for w, h in PRESETS])
        if self.classic:
            self.size_mode.addItem(THUMBNAIL_LABEL)
            self.preset.insertItem(1, THUMBNAIL_LABEL)
        self.preset.currentIndexChanged.connect(self._preset)
        self.percent = _spin(100, 1, 2000, "%")
        self.percent_slider = QSlider(Qt.Horizontal)
        self.percent_slider.setAccessibleName("按比例放大缩小")
        self.percent_slider.setRange(1, 250)
        self.percent_slider.setValue(100)
        self.percent_slider.valueChanged.connect(self.percent.setValue)
        self.percent.valueChanged.connect(self._percent_changed)
        self.lock_ratio = QCheckBox("锁定比例")
        self.lock_ratio.setToolTip("按当前宽高比例联动，选择常用尺寸会更新比例。")
        self.lock_ratio.toggled.connect(self._ratio_checked)
        self.width_px.valueChanged.connect(lambda _: self._ratio_adjust(True))
        self.height_px.valueChanged.connect(lambda _: self._ratio_adjust(False))
        self.rotation = _combo(["不旋转", "顺时针 90°", "旋转 180°", "逆时针 90°"])
        self.flip = _combo(["不翻转", "水平翻转", "垂直翻转"])
        self.mark = QLineEdit()
        self.mark.setMaxLength(32767 if self._logo_page else 160)
        self.mark.setPlaceholderText("留空不加水印")
        self.stamp = _combo(["文字", "图片"])
        self.logo_pick = _button("选择图片" if self._logo_page else "选图", self._open_logo)
        self.anchor = _combo(POSITIONS)
        self.opacity = _spin(100 if self._focus_watermark else 80, 0 if self._focus_watermark else 1, 100, "%")
        self.mark_width = _spin(25, 1, 95, "%")
        self.font_btn = _button("字体与样式", self._choose_font)
        self.ink_btn = _button("文字颜色", self._set_ink)
        self.suffix = QLineEdit()
        self.suffix.setPlaceholderText("可选，如 _小图")
        self.suffix.setMaxLength(80)
        if self._logo_page:
            self.stamp.setCurrentIndex(1)
            self.stamp.hide()
            self.mark.setPlaceholderText("请选择水印图片")
            form.addRow("图片水印", _line(self.mark, self.logo_pick))
            self._build_logo(form)
        elif self._text_page:
            self.stamp.hide()
            self.mark.setPlaceholderText("请输入水印文字")
            form.addRow("添加文字", self.mark)
            self._build_logo(form)
            form.addRow("文字样式", _line(self.font_btn, self.ink_btn))
        else:
            self.pixels_radio = QRadioButton("宽")
            self.percent_radio = QRadioButton("按比例放大缩小")
            self.presets_radio = QRadioButton("常用尺寸")
            self.percent_radio.setChecked(True)
            self.size_buttons = QButtonGroup(self)
            for button in (self.pixels_radio, self.percent_radio, self.presets_radio):
                self.size_buttons.addButton(button)
            self.pixels_radio.clicked.connect(lambda: self.size_mode.setCurrentIndex(4))
            self.percent_radio.clicked.connect(lambda: self.size_mode.setCurrentIndex(5))
            self.presets_radio.clicked.connect(lambda: self.preset.setCurrentIndex(1))
            form.addRow("修改图片尺寸", _line(self.pixels_radio, self.width_px, "高", self.height_px, "像素"))
            form.addRow("", self.lock_ratio)
            form.addRow(self.percent_radio, _line(self.percent_slider, self.percent))
            form.addRow(self.presets_radio, self.preset)
            form.addRow("缩放方式", self.size_mode)
        form.addRow("另存格式" if self._logo_page else "格式", _line(self.format, "质量", self.quality))
        form.addRow("多帧", self.preserve_animation)
        form.addRow(self.animation_hint)
        first_extra = form.rowCount()
        form.addRow("大小上限", _line(self.max_kb, _hint("JPEG / WebP")))
        form.addRow("方向", _line(self.rotation, self.flip))
        form.addRow("筛选", self.only_oriented)
        if not self._logo_page and not self._text_page:
            form.addRow("水印", _line(self.stamp, self.mark, self.logo_pick))
            form.addRow("位置", _line(self.anchor, "不透明度", self.opacity))
            form.addRow("水印样式", _line(self.mark_width, self.font_btn, self.ink_btn))
        if self._logo_page or self._text_page:
            for index in range(first_extra, form.rowCount()):
                form.setRowVisible(index, False)
        form.addRow("文件名后缀", self.suffix)
        form.addRow(_hint("所有输出另存为新文件。自动校正照片方向，拍摄信息不会复制。"))
        self.format.currentIndexChanged.connect(self._format_changed)
        self.preserve_animation.clicked.connect(self._remember_frames)
        self.preserve_animation.toggled.connect(self._toggle)
        self.size_mode.currentIndexChanged.connect(self._toggle)
        self.stamp.currentIndexChanged.connect(self.mark.clear)
        self.stamp.currentIndexChanged.connect(self._toggle)

    def _build_logo(self, form):
        def control(title, value, minimum, maximum):
            slider = QSlider(Qt.Horizontal)
            slider.setAccessibleName(title)
            slider.setRange(minimum, maximum)
            slider.setValue(value)
            spin = _spin(value, minimum, maximum, "%")
            spin.setAccessibleName(title)
            slider.valueChanged.connect(spin.setValue)
            spin.valueChanged.connect(slider.setValue)
            form.addRow(title, _line(slider, spin))
            return slider, spin

        if self._logo_page:
            self.logo_slider, self.logo_scale = control("大小", 100, 1, 400)
        self.alpha_slider, self.transparency = control("透明度", 0, 0, 100)
        self.transparency.valueChanged.connect(lambda value: self.opacity.setValue(100 - value))
        self.opacity.valueChanged.connect(lambda value: self.transparency.setValue(100 - value))
        grid = QGridLayout()
        grid.setSpacing(3)
        self.anchor_grid = QButtonGroup(self)
        for i, text in enumerate(("↖", "↑", "↗", "←", "●", "→", "↙", "↓", "↘")):
            pos = 8 - i
            choice = QPushButton(text)
            choice.setToolTip(POSITIONS[pos])
            choice.setAccessibleName(POSITIONS[pos])
            choice.setCheckable(True)
            choice.setAutoDefault(False)
            choice.setFixedSize(38, 33)
            choice.setStyleSheet("QPushButton {padding:1px;} QPushButton:checked {background:#1776c4;color:white;}")
            self.anchor_grid.addButton(choice, pos)
            grid.addWidget(choice, i // 3, i % 3)
        self.anchor_grid.button(0).setChecked(True)
        self.anchor_grid.idClicked.connect(self.anchor.setCurrentIndex)
        self.anchor.currentIndexChanged.connect(lambda i: self.anchor_grid.button(i).setChecked(True))
        grid.setColumnStretch(3, 1)
        form.addRow("位置", grid)
        if self._logo_page:
            form.addRow(_hint("100% 按水印原始像素放置。超出画布的部分会裁掉，可先预览。"))

    def _percent_changed(self, value):
        if value > self.percent_slider.maximum():
            self.percent_slider.setMaximum(value)
        self.percent_slider.setValue(value)

    def _remember_frames(self):
        self._frames_explicit = True

    def _format_changed(self):
        if not self._frames_explicit:
            self.preserve_animation.setChecked(self.format.currentText() == ORIGINAL)
        self._toggle()

    def _ratio_checked(self, active):
        if active:
            self._locked_size = (self.width_px.value(), self.height_px.value())

    def _ratio_adjust(self, by_width):
        if not self._resize_sync:
            self._auto_pixels = False
        if not self._resize_sync and hasattr(self, "presets_radio") and self.presets_radio.isChecked():
            self.pixels_radio.setChecked(True)
            self.preset.setItemText(0, "选择常用尺寸并等比缩放")
        if self._resize_sync or not self.lock_ratio.isChecked() or not self.lock_ratio.isEnabled():
            return
        self._resize_sync = True
        try:
            w, h = self._locked_size
            if by_width:
                self.height_px.setValue(max(1, round(self.width_px.value() * h / w)))
            else:
                self.width_px.setValue(max(1, round(self.height_px.value() * w / h)))
        finally:
            self._resize_sync = False

    def _set_pixel_size(self, w, h):
        self._resize_sync = True
        try:
            self.width_px.setValue(w)
            self.height_px.setValue(h)
            self._locked_size = (w, h)
        finally:
            self._resize_sync = False

    def _preset(self, index):
        if not index:
            return
        self.preset.setCurrentIndex(0)
        if self.classic and index == 1:
            self.size_mode.setCurrentIndex(THUMBNAIL_MODE)
            return
        w, h = PRESETS[index - 1 - int(self.classic)]
        self.size_mode.setCurrentIndex(1)
        self._auto_pixels = False
        self._set_pixel_size(w, h)
        if hasattr(self, "presets_radio"):
            self.presets_radio.setChecked(True)
            self.preset.setItemText(0, f"{w} × {h}  等比缩放")

    def _build_orient(self, form):
        self.orient_copy = QRadioButton("另存到新目录（推荐）")
        self.orient_copy.setChecked(True)
        self.orient_write = QRadioButton("备份并覆盖原图")
        self.orient_format = _combo(["JPEG", "PNG", "WEBP", "TIFF"])
        form.addRow(_hint("只处理需要按 EXIF 方向转正的数码照片。不会根据内容猜测朝向。"))
        form.addRow(self.orient_copy)
        form.addRow("另存格式", self.orient_format)
        form.addRow(self.orient_write)
        form.addRow(_hint("覆盖仅支持单帧 JPG、PNG、WebP。每个原件在同目录保留为 .original.bak。"
                          "会重新编码图片，清除 EXIF。已完成的写回在取消后仍保留。"))
        self.orient_write.toggled.connect(self._orient_toggle)

    def _orient_toggle(self):
        writing = self.orient_write.isChecked()
        self.orient_format.setEnabled(not writing)
        if self.mode == "orient":
            self.output.setVisible(not writing)
            self.submit.setText("核对后写回…" if writing else "开始转正")

    def _build_rename(self, form):
        self.rename_tabs = QTabWidget()
        self.rename_tabs.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        form.addRow(self.rename_tabs)

        def sheet(title):
            box = QWidget()
            branch = QFormLayout(box)
            branch.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
            branch.setContentsMargins(10, 12, 10, 12)
            branch.setVerticalSpacing(9)
            self.rename_tabs.addTab(box, title)
            return branch

        naming = sheet("整体")
        replace = sheet("替换")
        change = sheet("添加 / 删除")
        self.template = QLineEdit()
        self.template.setPlaceholderText("例如 A_# 生成 A_1，留空沿用原名")
        self.start = _spin(1, 0, 99999999)
        self.digits = _spin(1, 1, 12)
        self.pad = QCheckBox("不足位补齐")
        self.pad.setChecked(True)
        self.letters = QCheckBox("字母编号")
        self.sequence = _combo(["数字", "大写 A…Z", "小写 a…z"])
        self.sequence.setEnabled(False)
        self._letter_case = 2
        self.step = _spin(1, 1, 99999)
        self.find, self.repl = QLineEdit(), QLineEdit()
        self.find.setPlaceholderText("原名中的文字")
        self.repl.setPlaceholderText("留空可删除匹配文字")
        self.case = _combo(["不变", "全部小写", "全部大写"])
        self.extension = _combo(["不变", "全部小写", "全部大写"])
        self.new_extension = QLineEdit()
        self.new_extension.setPlaceholderText("改为，如 jpg")
        self.new_extension.setMaxLength(13)
        self.prefix, self.postfix = QLineEdit(), QLineEdit()
        self.insert = QLineEdit()
        self.insert.setPlaceholderText("要插入的文字")
        self.position = _spin(1, 0, 255)
        self.position.setSpecialValueText("末尾")
        self.delete_at = _spin(1, 0, 255)
        self.delete_at.setSpecialValueText("末尾")
        self.delete_count = _spin(1, 1, 255, " 字")
        self.remove_text = QLineEdit()
        self.resolve = QCheckBox("自动解决命名冲突")
        self.hide_main = QCheckBox("隐藏主界面")
        self.hide_main.setEnabled(self.parentWidget() is not None)
        self._hid_parent = False
        self.hide_main.toggled.connect(self._hide_parent)
        naming.addRow("命名规则", self.template)
        naming.addRow(_line(_button("* 原名", lambda: self.template.insert("*")),
                            _button("# 编号", lambda: self.template.insert("#")),
                            _button("仅用原名", lambda: self.template.setText("*"))))
        naming.addRow(_hint("# 代表序号，* 代表原名。可用 {序号}、{原名}、{文件夹}、{日期}（修改日期）。"))
        naming.addRow("开始于", _line(self.start, "增量", self.step))
        naming.addRow("位数", _line(self.digits, self.pad))
        naming.addRow("编号类型", _line(self.letters, self.sequence))
        naming.addRow("主文件名", self.case)
        self.override_ext = QCheckBox("扩展名改成")
        self.override_ext.toggled.connect(self.new_extension.setEnabled)
        self.new_extension.setEnabled(False)
        self.new_extension.textChanged.connect(lambda text: self.override_ext.setChecked(bool(text)) if text else None)
        self.override_ext.toggled.connect(self._preview_names)
        naming.addRow("扩展名", _line(self.extension, self.override_ext, self.new_extension))
        replace.addRow("把", self.find)
        replace.addRow("替换成", self.repl)
        replace.addRow(_hint("先替换原名中的所有匹配文字，再按整体规则生成新名称。"))
        replace.addRow(_button("只使用原名和替换规则", self._replace_only))
        change.addRow("文件名前添加", self.prefix)
        change.addRow("文件名后添加", self.postfix)
        change.addRow("删除指定文字", self.remove_text)
        self.delete_enabled = QCheckBox("扩展删除")
        self.insert_enabled = QCheckBox("扩展添加")
        for control, fields in ((self.delete_enabled, (self.delete_at, self.delete_count)),
                                (self.insert_enabled, (self.position, self.insert))):
            for field in fields:
                field.setEnabled(False)
                control.toggled.connect(field.setEnabled)
            control.toggled.connect(self._preview_names)
        self.delete_count.valueChanged.connect(lambda value: self.delete_enabled.setChecked(True) if value else None)
        self.insert.textChanged.connect(lambda text: self.insert_enabled.setChecked(True) if text else None)
        change.addRow(self.delete_enabled, _line(self.delete_at, "共删除", self.delete_count))
        change.addRow(self.insert_enabled, _line(self.position, self.insert))
        change.addRow(_hint("使用生成后的主文件名，从第 1 个字符开始计数。先删除文字，再按位置删除和插入，最后添加前后缀。"))
        change.addRow(_button("仅使用原名和增删规则", self._change_only))
        form.addRow(_line(self.resolve, self.hide_main))
        form.addRow(_hint("三个标签中的规则会一起应用。改名记录保存在首个改名文件的目录。关闭窗口前可撤销。"))
        for edit in (self.template, self.find, self.repl, self.insert, self.new_extension,
                     self.prefix, self.postfix, self.remove_text):
            edit.textChanged.connect(self._preview_names)
        for spin in (self.start, self.digits, self.step, self.position, self.delete_at, self.delete_count):
            spin.valueChanged.connect(self._preview_names)
        for control in (self.case, self.extension, self.sequence):
            control.currentIndexChanged.connect(self._preview_names)
        self.sequence.currentIndexChanged.connect(self._padding)
        self.letters.toggled.connect(
            lambda enabled: self.sequence.setCurrentIndex(self._letter_case if enabled else 0))
        self.pad.toggled.connect(self._padding)
        self.pad.toggled.connect(self._preview_names)
        self.resolve.toggled.connect(self._preview_names)

    def _padding(self):
        numeric = self.sequence.currentIndex() == 0
        if not numeric:
            self._letter_case = self.sequence.currentIndex()
        self.sequence.setEnabled(not numeric)
        self.letters.setChecked(not numeric)
        self.start.setMinimum(0 if numeric else 1)
        self.pad.setEnabled(numeric)
        self.digits.setEnabled(numeric and self.pad.isChecked())

    def _reset_naming(self):
        self.override_ext.setChecked(False)
        self.template.setText("*")
        self.case.setCurrentIndex(0)
        self.extension.setCurrentIndex(0)
        self.new_extension.clear()
        self.sequence.setCurrentIndex(0)

    def _replace_only(self):
        self._reset_naming()
        for field in (self.insert, self.remove_text, self.prefix, self.postfix):
            field.clear()
        self.delete_count.setValue(1)
        self.delete_enabled.setChecked(False)
        self.insert_enabled.setChecked(False)

    def _change_only(self):
        self._reset_naming()
        self.find.clear()
        self.repl.clear()

    def _hide_parent(self, hidden):
        parent = self.parentWidget()
        if parent is None:
            return
        if hidden and parent.isVisible():
            self._hid_parent = True
            parent.hide()
        elif not hidden and self._hid_parent:
            self._hid_parent = False
            parent.show()

    def done(self, result):
        if self._hid_parent:
            self.hide_main.setChecked(False)
        self.print_passwords.clear()
        super().done(result)


    def _build_pdf(self, form):
        self.paper = _combo(["按实际尺寸", "A4 纵向", "A4 横向", "A4 自动方向"])
        self.dpi = _spin(150, 36, 600, " dpi")
        self.pdf_quality = _spin(92, 1, 100, "%")
        form.addRow("页面大小", self.paper)
        form.addRow("分辨率", self.dpi)
        form.addRow("图片质量", self.pdf_quality)
        form.addRow(_hint("每张图占一页，透明区域填白。按左侧顺序合并为一个 PDF，重复的文件名会自动加序号。"))

    def _build_collage(self, form):
        self.layout_mode = _combo(["网格", "纵向长图", "横向长图"])
        self.cols = _spin(2, 1, 50)
        self.cw, self.ch = _spin(640), _spin(480)
        self.gap = _spin(12, 0, 1000, " px")
        self.fit = QCheckBox("居中裁剪填满")
        self.collage_format = _combo(["PNG", "JPEG"])
        form.addRow("布局", self.layout_mode)
        form.addRow("每行张数", self.cols)
        form.addRow("单图宽度", self.cw)
        form.addRow("单图高度", self.ch)
        form.addRow("间距", self.gap)
        form.addRow("格式", self.collage_format)
        form.addRow("", self.fit)
        form.addRow(_hint("长图按指定宽度或高度等比拼接，网格按单图宽高布局。"))
        self.layout_mode.currentIndexChanged.connect(self._toggle)

    def _build_gif(self, form):
        self.gw, self.gh = _spin(640), _spin(480)
        self.delay = _spin(500, 10, 60000, " 毫秒")
        self.delay.setSingleStep(10)
        self.loop = _spin(0, 0, 65535, " 次")
        self.loop.setSpecialValueText("无限循环")
        form.addRow("画布宽度", self.gw)
        form.addRow("画布高度", self.gh)
        form.addRow("帧间隔", self.delay)
        form.addRow("额外循环", self.loop)
        form.addRow(_hint("按左侧顺序，每张图片取第一帧，等比缩放至画布大小。建议间隔为 10 毫秒的整数倍。"))

    def _build_print(self, form):
        self.printer_name = ""
        self.printer_button = _button("系统默认打印机", self._choose_printer)
        self.printer_button.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.printer_button.setToolTip("选择打印机，设备属性可在最终打印窗口中设置")
        self.print_cols = _spin(1, 1, 12)
        self.print_rows = _spin(1, 1, 12)
        self.print_gap = _spin(3, 0, 60, " mm")
        self.print_size = _combo(["A4", "A3", "A5", "B5", "Letter", "Legal"])
        self.print_direction = _combo(["纵向", "横向"])
        self.print_color = _combo(["彩色", "灰度"])
        self.print_quality = _combo(["150 dpi", "300 dpi", "600 dpi"])
        self.print_quality.setCurrentIndex(1)
        self.print_copies = _spin(1, 1, 999, " 份")
        self.print_order = _combo(["逐份打印", "逐页打印"])
        self.print_duplex = _combo(["打印机默认", "单面", "双面 · 长边", "双面 · 短边"])
        self.print_fit = QCheckBox("居中裁剪填满")
        self.print_labels = QCheckBox("下方显示文件名")
        self.print_lines = QCheckBox("添加分割线")
        self.print_flow = _combo(["先横后竖", "先竖后横"])
        self.print_scale = _combo(["适应纸张", "原始比例", "自定比例", "自由控制"])
        self.print_width = _spin(1800, 1, 65500, " px")
        self.print_height = _spin(1200, 1, 65500, " px")
        self.print_width.setEnabled(False)
        self.print_height.setEnabled(False)
        self.print_percent = _spin(100, 1, 1000, "%")
        self.print_percent.setEnabled(False)
        self.print_scale.currentIndexChanged.connect(self._print_scale_changed)
        self.print_auto = QCheckBox("自动旋转")
        self.print_rotate = _combo(["不旋转", "顺时针 90°", "旋转 180°", "逆时针 90°"])
        self.print_angle = _spin(0, -180, 180, "°")
        self.angle_slider = QSlider(Qt.Horizontal)
        self.angle_slider.setRange(-180, 180)
        self.angle_slider.setAccessibleName("图片旋转角度")
        self.angle_slider.valueChanged.connect(self.print_angle.setValue)
        self.print_angle.valueChanged.connect(self.angle_slider.setValue)
        self.print_rotate.currentIndexChanged.connect(
            lambda i: self.print_angle.setValue((0, 90, 180, -90)[i]) if i >= 0 else None)
        self.print_angle.valueChanged.connect(self._sync_angle)
        self.shift_x = _spin(0, -100, 100, "%")
        self.shift_y = _spin(0, -100, 100, "%")
        self.print_content = _combo(["文档和注释", "仅当前文档"])
        self.print_align = _combo(POSITIONS)
        self.print_align.setCurrentIndex(4)
        self._loading_placement = False
        self._base_placement = self._read_placement()
        self.print_target = _combo(["整批默认"])
        self.print_target.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.print_target.setMinimumContentsLength(8)
        self.print_target.setAccessibleName("打印调整范围")
        self.print_target.currentIndexChanged.connect(self._target_changed)
        self.reset_placement = _button("恢复默认", self._reset_placement)
        self.reset_placement.setToolTip("清除本文件的独立设置，重新跟随整批默认设置")
        self.copy_placement = _button("应用到全部", self._copy_placement)
        self.copy_placement.setToolTip("将当前缩放、位置、旋转应用于所有图片和文档，清除单独设置")
        self.scope_hint = _hint("")
        self.scope_box = QWidget()
        scope = QVBoxLayout(self.scope_box)
        scope.setContentsMargins(0, 0, 0, 0)
        scope.addLayout(_line("调整范围", self.print_target, self.reset_placement))
        scope.addLayout(_line(self.scope_hint, self.copy_placement))
        for control in (self.print_scale, self.print_align):
            control.currentIndexChanged.connect(self._placement_changed)
        for control in (self.print_percent, self.print_width, self.print_height,
                        self.print_angle, self.shift_x, self.shift_y):
            control.valueChanged.connect(self._placement_changed)
        for control in (self.print_fit, self.print_auto):
            control.toggled.connect(self._placement_changed)
        for spin in (self.print_cols, self.print_rows, self.print_copies):
            spin.valueChanged.connect(self._print_total)
        self.print_duplex.currentIndexChanged.connect(self._print_total)
        form.addRow("常用排版", _line(_button("发票 · 一页两张", lambda: self._print_preset(1, 2)),
                                      _button("一页一张", lambda: self._print_preset(1, 1))))
        form.addRow("选择打印机", self.printer_button)
        form.addRow("纸张与方向", _line(self.print_size, self.print_direction))
        form.addRow("颜色与质量", _line(self.print_color, self.print_quality))
        form.addRow("整批份数", _line(self.print_copies, self.print_order))
        form.addRow("双面", self.print_duplex)
        form.addRow("每页排版", _line(self.print_cols, "列", self.print_rows, "行"))
        form.addRow("图片间距", _line(self.print_gap, self.print_lines))
        form.addRow("排列顺序", self.print_flow)
        form.addRow("打印内容", self.print_content)
        form.addRow(self.scope_box)
        form.addRow("缩放", _line(self.print_scale, self.print_percent))
        form.addRow("自由控制", _line("宽", self.print_width, "高", self.print_height))
        form.addRow("旋转", _line(self.print_rotate, self.print_auto))
        form.addRow("角度", _line(self.angle_slider, self.print_angle))
        form.addRow("图片位置", self.print_align)
        form.addRow("位置微调", _line("水平", self.shift_x, "垂直", self.shift_y))
        form.addRow("", self.print_fit)
        for control in (self.print_direction, self.print_size, self.print_color,
                        self.print_quality, self.print_flow, self.print_content):
            control.currentIndexChanged.connect(self._queue_proof)
        for control in (self.print_labels, self.print_lines):
            control.toggled.connect(self._queue_proof)
        self.print_gap.valueChanged.connect(self._queue_proof)
        form.addRow(_hint("双面、颜色、份数及纸盒以设备和系统打印窗口的最终设置为准。"))
        form.addRow("", self.print_labels)
        form.addRow(_hint("双击左侧文件可选打印页码、奇偶页和文件份数。支持图片、PDF、PDF 兼容的 AI 和静态 OFD。"
                          "打印按图像渲染，缩放超过图格会裁剪。注释开关只影响 PDF 文件自带的批注。"))

    def _print_preset(self, cols, rows):
        self.print_target.setCurrentIndex(0)
        self.shift_x.setValue(0)
        self.shift_y.setValue(0)
        self.print_cols.setValue(cols)
        self.print_rows.setValue(rows)
        self.print_fit.setChecked(False)
        self.print_labels.setChecked(False)
        self.print_lines.setChecked(rows > 1)
        self.print_align.setCurrentIndex(4)
        self.print_scale.setCurrentIndex(0)
        self.print_rotate.setCurrentIndex(0)
        self.print_auto.setChecked(False)

    @property
    def mode(self):
        return self._modes[self.action.currentIndex()]

    def _switch(self):
        mode = self.mode
        self._set_proof(mode == "print" and bool(self._paths))
        self.thumbnails.setVisible(mode in ("convert", "orient"))
        self.setWindowTitle({"convert": "批量添加文字" if self._text_page else "批量图片转换",
                             "rename": "批量重命名"}.get(mode, MODES[mode]))
        self.content.setDirection(QBoxLayout.RightToLeft if mode == "rename" else QBoxLayout.LeftToRight)
        self.move_first.setVisible(mode == "rename")
        self.move_last.setVisible(mode == "rename")
        if mode != "rename":
            self.hide_main.setChecked(False)
        self.add_button.setText("添加图片或文档" if mode == "print" else "添加图片")
        self.print_bar.setVisible(mode == "print")
        self.print_info.setVisible(mode == "print")
        for index in range(self.pages.count()):
            policy = QSizePolicy.Policy.Preferred if index == self.action.currentIndex() else QSizePolicy.Policy.Ignored
            self.pages.widget(index).setSizePolicy(policy, policy)
        self.pages.setCurrentIndex(self.action.currentIndex())
        self.pages.updateGeometry()
        self.options_scroll.verticalScrollBar().setValue(0)
        self.output.setVisible(mode not in ("rename", "print"))
        self.filename.setVisible(mode in ("pdf", "gif", "collage"))
        self.filename.setText(dict(pdf="图片合集", gif="动图", collage="拼图").get(mode, ""))
        self.bg_color.setVisible(mode in ("gif", "collage"))
        self.preview.setVisible(mode in ("convert", "collage"))
        self.preview.setText("预览拼图" if mode == "collage" else "预览所选图片")
        self.submit.setText({"print": "打印预览", "rename": "开始重命名",
                             "convert": "开始转换"}.get(mode, "开始导出"))
        if mode == "convert" and self._logo_page:
            self.setWindowTitle("批量添加水印")
            self.submit.setText("开始添加水印")
            self.preview.setText("预览水印")
        if mode == "convert" and self._text_page:
            self.submit.setText("开始添加文字")
            self.preview.setText("预览文字")
        self.status.setText("拖动位置，滚轮缩放，按住 Ctrl 滚动旋转。文档按文件调整。" if mode == "print"
                            else "请核对右侧改名预览。" if mode == "rename" else "可拖入图片和文件夹。")
        if mode == "orient":
            self.orient_copy.setChecked(True)
            self._orient_toggle()
        self._toggle()
        self._refresh()

    def _toggle(self):
        fmt = self.format.currentText()
        preserve = self.preserve_animation.isChecked()
        self.quality.setEnabled(fmt in (ORIGINAL, "JPEG", "WEBP", "AVIF", "HEIF"))
        self.max_kb.setEnabled(fmt in ("JPEG", "WEBP") and not preserve)
        if not preserve:
            hint = "仅导出首帧。整段动画可选 GIF、PNG（APNG）或 WebP。"
        elif fmt == ORIGINAL:
            hint = ("按实际格式另存，保留 GIF、APNG、WebP 的动画帧和 TIFF 的各页。"
                    "APNG 静态封面会跳过。无法按原格式编码的文件会提示改选格式。")
        elif fmt == "TIFF":
            hint = "保留多页 TIFF 的全部页面。其他动画请切换到 GIF、PNG（APNG）或 WebP。"
        elif fmt not in ANIMATED_OUTPUTS:
            hint = "当前格式无法保存动画，请切换到 GIF、PNG（APNG）或 WebP。"
        else:
            hint = ("保留播放帧和循环次数，跳过 APNG 静态封面。仅预览首个播放帧。"
                    "动画 WebP 使用无损编码，质量仅用于静态图。GIF 按 10 毫秒取整。"
                    "每个动图最多 2000 帧，帧画布合计最多 256 MiB。")
        self.animation_hint.setText(hint)
        m = self.size_mode.currentIndex()
        if m not in (1, 4, 6, THUMBNAIL_MODE):
            self.lock_ratio.setChecked(False)
        self.lock_ratio.setEnabled(m in (1, 4, 6))
        self.width_px.setEnabled(m in (1, 2, 4, 6))
        self.height_px.setEnabled(m in (1, 3, 4, 6))
        if hasattr(self, "percent_radio"):
            preset = m == 1 and self.presets_radio.isChecked()
            if m == THUMBNAIL_MODE:
                self.presets_radio.setChecked(True)
                self.preset.setItemText(0, THUMBNAIL_LABEL)
            elif not preset:
                (self.percent_radio if m == 5 else self.pixels_radio).setChecked(True)
                self.preset.setItemText(0, "选择常用尺寸并等比缩放")
            self.percent.setEnabled(m == 5)
            self.percent_slider.setEnabled(m == 5)
        self.logo_pick.setVisible(self.stamp.currentIndex() == 1)
        self.mark_width.setVisible(self.stamp.currentIndex() == 1 and not self._logo_page)
        self.font_btn.setVisible(self.stamp.currentIndex() == 0)
        self.ink_btn.setVisible(self.stamp.currentIndex() == 0)
        layout = self.layout_mode.currentIndex()
        self.cols.setEnabled(layout == 0)
        self.cw.setEnabled(layout != 2)
        self.ch.setEnabled(layout != 1)
        self.fit.setEnabled(layout == 0)

    def _open(self):
        mask = (MASK.replace("图片 (", "图片或文档 (*.pdf *.ai *.ofd ") +
                ";;文档 (*.pdf *.ai *.ofd)") if self.mode == "print" else MASK
        self._add(QFileDialog.getOpenFileNames(self, self.add_button.text(), "", mask + ";;所有文件 (*)")[0])

    def _open_folder(self):
        path = QFileDialog.getExistingDirectory(self, "添加文件夹")
        if path:
            self._add([path])

    def _browse(self):
        folder = QFileDialog.getExistingDirectory(self, "保存至", self.folder.text())
        if folder:
            self.folder.setText(folder)

    def _open_logo(self):
        path = QFileDialog.getOpenFileName(self, "水印图片", "", MASK)[0]
        if path:
            self.mark.setText(path)

    def _choose_font(self):
        ok, font = QFontDialog.getFont(self._font, self, "水印字体")
        if ok:
            self._font = font
            self.font_btn.setText(f"字体 · {font.pointSize()} pt")
            self.font_btn.setToolTip(font.family())

    def _set_ink(self):
        c = QColorDialog.getColor(QColor(self._ink), self, "文字颜色")
        if c.isValid():
            self._ink = c.name()
            self.ink_btn.setStyleSheet(f"border-left:6px solid {self._ink};")

    def _set_color(self):
        c = QColorDialog.getColor(QColor(self._color), self, "背景色")
        if c.isValid():
            self._color = c.name()
            self._refresh_color()

    def _refresh_color(self):
        self.bg_color.setText(f"背景色  {self._color}")
        self.bg_color.setStyleSheet(f"border-left:6px solid {self._color};")

    def _reveal(self):
        if self._outputs:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(self._outputs[0].parent)))

    def dragEnterEvent(self, event):
        if not self._job and any(url.isLocalFile() for url in event.mimeData().urls()):
            event.acceptProposedAction()

    def dropEvent(self, event):
        if not self._job:
            self._add([u.toLocalFile() for u in event.mimeData().urls() if u.isLocalFile()])
            event.acceptProposedAction()

    def _is_cache(self, folder):
        """Keep outputs outside scratch trees, even after clearing the input list."""
        folder = folder.resolve()
        if self._ofd_cache and folder.is_relative_to(self._ofd_cache):
            return True
        if not folder.is_relative_to(self._temp_root):
            return False
        parts = folder.relative_to(self._temp_root).parts
        return bool(parts and parts[0].casefold().startswith(SCRATCH_PREFIXES))

    def _add(self, paths):
        known = set(self._paths)
        try:
            for item in paths:
                p = Path(item).absolute()
                entries = [p]
                if p.is_dir():
                    allowed = INPUT_FORMATS.copy()
                    if self.mode == "print":
                        allowed.update(("pdf", "ai", "ofd"))
                    entries = sorted((child for child in p.iterdir() if child.suffix[1:].lower() in allowed),
                                     key=lambda path: natural(path.name))
                for entry in entries:
                    if entry not in known and entry.is_file():
                        known.add(entry)
                        self._paths.append(entry)
        except OSError as exc:
            _message(self, exc)
        if self._paths and not self.folder.text():
            base = self._paths[0].parent
            if self._is_cache(base):
                pictures = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.PicturesLocation)
                base = Path(pictures) if pictures else Path.home() / "Pictures"
            self.folder.setText(str(base / "导出"))
        self._refresh()

    def _sort(self):
        self._paths.sort(key=lambda p: natural(p.name), reverse=self._descending)
        self._descending = not self._descending
        self.sort_btn.setText("名称 ↓" if self._descending else "名称 ↑")
        self._refresh()

    def _move_row(self, step):
        i = self.table.currentRow()
        target = max(0, min(i + step, len(self._paths) - 1))
        if i >= 0 and i != target:
            self._paths.insert(target, self._paths.pop(i))
            self._refresh()
            self.table.selectRow(target)

    def _clear(self):
        self._paths.clear()
        self._refresh()

    def _remove(self):
        exclude = {item.row() for item in self.table.selectionModel().selectedRows()}
        self._paths = [p for i, p in enumerate(self._paths) if i not in exclude]
        self._refresh()

    def _print_scale_changed(self, index):
        self.print_width.setEnabled(index == 3)
        self.print_height.setEnabled(index == 3)
        self.print_percent.setEnabled(index == 2)
        self.print_fit.setEnabled(index == 0)

    def _sync_angle(self, angle):
        blocked = self.print_rotate.blockSignals(True)
        try:
            self.print_rotate.setCurrentIndex(angle % 360 // 90 if angle % 90 == 0 else -1)
            self.print_rotate.setPlaceholderText("自定义角度")
        finally:
            self.print_rotate.blockSignals(blocked)

    def _read_placement(self):
        scale = self.print_scale.currentIndex()
        return PrintLayout(
            auto_rotate=self.print_auto.isChecked(), fill=scale == 0 and self.print_fit.isChecked(),
            custom_percent=scale == 2,
            rotation=self.print_angle.value() % 360,
            shift_x=self.shift_x.value(), shift_y=self.shift_y.value(),
            width_px=self.print_width.value() if scale == 3 else 0,
            height_px=self.print_height.value() if scale == 3 else 0,
            percent=(0, 100, self.print_percent.value(), 0)[scale], alignment=self.print_align.currentIndex())

    def _print_layout(self):
        return replace(self._base_placement, lines=self.print_lines.isChecked(),
                       column_first=self.print_flow.currentIndex() == 1,
                       annots=self.print_content.currentIndex() == 0)

    def _render_pages(self, device, *, proof_page=None, proof_cells=None):
        layout = self._print_layout()
        return print_pages(device, self._paths, self.print_cols.value(), self.print_rows.value(),
                           self.print_gap.value(), layout.fill, self.print_labels.isChecked(),
                           self.print_rules, layout, self.print_passwords, proof_page=proof_page,
                           proof_cells=proof_cells)

    def _target_path(self):
        name = self.print_target.currentData()
        return Path(name) if name else None

    def _pick_print_row(self, row, column):
        if self.mode == "print" and self._target_path() is not None and 0 <= row < len(self._paths):
            self.print_target.setCurrentIndex(max(0, self.print_target.findData(str(self._paths[row]))))

    def _sync_targets(self):
        # Absolute paths are stable across sorting, duplicate basenames and page changes.
        target = self._target_path()
        blocked = self.print_target.blockSignals(True)
        old = self.proof_files.blockSignals(True)
        try:
            self.print_target.clear()
            self.print_target.addItem("整批默认")
            self.proof_files.clear()
            for row, path in enumerate(self._paths, 1):
                self.proof_files.addItem(f"{row} · {path.name}")
                self.proof_files.item(row-1).setToolTip(str(path))
            self.proof_files.setVisible(len(self._paths) > 1)
            # Keep image indexes stable; list documents after the images.
            for row, path in sorted(enumerate(self._paths, 1),
                                    key=lambda entry: entry[1].suffix.lower() in DOCUMENTS):
                self.print_target.addItem(f"{row} · {path.name}", str(path))
                index = self.print_target.count() - 1
                self.print_target.setItemData(index, str(path), Qt.ToolTipRole)
                if path == target:
                    self.print_target.setCurrentIndex(index)
            self.scope_box.setVisible(self.print_target.count() > 1)
        finally:
            self.print_target.blockSignals(blocked)
            self.proof_files.blockSignals(old)
        self._target_changed()

    def _scope_status(self):
        path = self._target_path()
        custom = path is not None and self.print_rules.get(path, PrintRule()).placement is not None
        count = sum(rule.placement is not None for rule in self.print_rules.values())
        self.reset_placement.setEnabled(custom)
        self.copy_placement.setEnabled(bool(count))
        self.print_target.setToolTip(str(path) if path else "控制所有未单独调整的图片及文档")
        if path is None:
            self.scope_hint.setText(f"{count} 份文件已单独调整" if count else "选中文件可单独调整")
        else:
            self.scope_hint.setText("本文件已单独调整" if custom else "更改仅影响本文件")

    def _target_changed(self):
        path = self._target_path()
        item = self.print_rules.get(path, PrintRule()).placement or self._base_placement
        self._loading_placement = True
        try:
            self.print_scale.setCurrentIndex(3 if item.width_px else 2 if item.custom_percent
                                             else 1 if item.percent else 0)
            self.print_width.setValue(item.width_px or 1800)
            self.print_height.setValue(item.height_px or 1200)
            self.print_percent.setValue(item.percent or 100)
            self.print_fit.setChecked(item.fill)
            self.print_angle.setValue(item.rotation if item.rotation <= 180 else item.rotation-360)
            self.print_auto.setChecked(item.auto_rotate)
            self.print_align.setCurrentIndex(item.alignment)
            self.shift_x.setValue(item.shift_x)
            self.shift_y.setValue(item.shift_y)
        finally:
            self._loading_placement = False
        self._scope_status()
        blocked = self.proof_files.blockSignals(True)
        try:
            self.proof_files.setCurrentRow(self._paths.index(path) if path in self._paths else -1)
        finally:
            self.proof_files.blockSignals(blocked)
        self.proof.active = path
        self.proof.update()
        if not self._proof_picking:
            self._locate_target()
            self._queue_proof()

    def _locate_target(self):
        path = self._target_path()
        if path and self.submit.isEnabled() and path in self._print_counts:
            offset = 0
            for p in self._paths:
                if p == path:
                    break
                offset += len(print_sequence(self._print_counts[p], self.print_rules.get(p, PrintRule())))
            per_sheet = self.print_cols.value() * self.print_rows.value()
            length = len(print_sequence(self._print_counts[path], self.print_rules.get(path, PrintRule())))
            # A repeated file or a multipage document may already be visible on a later sheet.
            first = (self.proof_page.value() - 1) * per_sheet
            if first >= offset + length or first + per_sheet <= offset:
                self.proof_page.setValue(1 + offset // per_sheet)

    def _placement_changed(self):
        if self._loading_placement:
            return
        path = self._target_path()
        item = self._read_placement()
        if path is None:
            self._base_placement = item
        else:
            self.print_rules[path] = replace(self.print_rules.get(path, PrintRule()), placement=item)
            self._locate_target()
        self._scope_status()
        self._queue_proof()

    def _reset_placement(self):
        path = self._target_path()
        if path in self.print_rules:
            self.print_rules[path] = replace(self.print_rules[path], placement=None)
            self._target_changed()

    def _copy_placement(self):
        self._base_placement = self._read_placement()
        for path, rule in self.print_rules.items():
            if rule.placement is not None:
                self.print_rules[path] = replace(rule, placement=None)
        self.print_target.setCurrentIndex(0)
        self._scope_status()
        self._queue_proof()

    def _page_count(self, path):
        if path.suffix.lower() not in DOCUMENTS:
            return 1
        stamp = fingerprint(path)
        if path not in self._count_cache or stamp != self._count_cache[path][0]:
            with print_document(path, self.print_passwords.get(path)) as doc:
                self._count_cache[path] = (stamp, len(doc))
        return self._count_cache[path][1]

    def _print_total(self):
        self._queue_proof()
        if not self._paths or self._print_errors:
            self.proof_page.setMaximum(1)
        if self.mode != "print" or not self._paths:
            return
        if self._print_errors:
            path, error = next(iter(self._print_errors.items()))
            self.submit.setEnabled(False)
            self.print_info.setText(f"{path.name[:42]} · {error[:90]}")
            return
        try:
            total = sum(len(print_sequence(self._print_counts[p], self.print_rules.get(p, PrintRule())))
                        for p in self._paths)
            if total > PRINT_LIMIT:
                raise ValueError("单批打印上限 10000 页，请减少文件或份数。")
        except (KeyError, ValueError) as exc:
            self.submit.setEnabled(False)
            self.print_info.setText(str(exc))
            return
        sides = math.ceil(total / (self.print_cols.value() * self.print_rows.value()))
        self.proof_page.setMaximum(max(1, sides))
        duplex = self.print_duplex.currentIndex() > 1
        copies = self.print_copies.value()
        sheets = math.ceil(sides / (2 if duplex else 1)) * copies
        estimate = "按单面估算" if self.print_duplex.currentIndex() == 0 else "预计"
        self.print_info.setText(f"每批 {total} 页，排版后 {sides} 面  ×  {copies} 份，{estimate} {sheets} 张纸")
        self.submit.setEnabled(True)
        self._locate_target()

    def _edit_print_row(self, _item=None, *, every=False):
        if self.mode != "print":
            return
        rows = range(len(self._paths)) if every else sorted(x.row() for x in self.table.selectionModel().selectedRows())
        if not rows:
            self.status.setText("请先选中文件，或点击批量设置。")
            return
        paths = [self._paths[n] for n in rows]
        if any(p not in self._print_counts for p in paths):
            self.status.setText("请先移除无法读取的文件，或输入文档密码。")
            return
        initial = self.print_rules.get(paths[0], PrintRule())
        dialog = QDialog(self)
        dialog.setWindowTitle("打印范围与份数")
        layout = QFormLayout(dialog)
        dialog.setMinimumWidth(390)
        layout.addRow(_hint(f"已选 {len(paths)} 个文件。页码按每个文档分别计算，图片按一页处理。"))
        expr = QLineEdit(initial.pages)
        expr.setPlaceholderText("留空打印所有页，例如 1,5-12")
        expr.setMaxLength(2048)
        subset = _combo(["所有页面", "范围中的奇数页面", "范围中的偶数页面"])
        subset.setCurrentIndex(initial.subset)
        copies = _spin(initial.copies, 1, 999, " 份")
        single = len(paths) == 1
        page_switch = QCheckBox("修改范围")
        page_switch.setChecked(single)
        copy_switch = QCheckBox("修改份数")
        copy_switch.setChecked(True)
        layout.addRow(page_switch, expr)
        layout.addRow("页面子集", subset)
        layout.addRow(copy_switch, copies)
        page_switch.toggled.connect(expr.setEnabled)
        page_switch.toggled.connect(subset.setEnabled)
        copy_switch.toggled.connect(copies.setEnabled)
        expr.setEnabled(single)
        subset.setEnabled(single)
        if single:
            layout.addRow(_hint(f"{paths[0].name[:50]}  ·  共 {self._print_counts[paths[0]]} 页"))
            owner = self.parentWidget()
            if (owner and hasattr(owner, "current") and getattr(owner, "path", None)
                    and Path(owner.path).resolve() == paths[0].resolve()):
                def current():
                    page_switch.setChecked(True)
                    expr.setText(str(owner.current + 1))
                    subset.setCurrentIndex(0)
                layout.addRow("", _button("当前页面", current))
        problem = _hint("")
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        layout.addRow(problem)
        layout.addRow(buttons)

        def apply():
            if not (copy_switch.isChecked() or page_switch.isChecked()):
                problem.setText("请指定需要修改的选项。")
                return
            try:
                self._set_print_rules(paths, expr.text().strip() if page_switch.isChecked() else None,
                                      subset.currentIndex(), copies.value() if copy_switch.isChecked() else None)
            except ValueError as exc:
                problem.setText(str(exc))
                return
            dialog.accept()

        buttons.accepted.connect(apply)
        buttons.rejected.connect(dialog.reject)
        try:
            dialog.exec()
        finally:
            buttons.accepted.disconnect(apply)
            # Release the temporary form before destroying its owner. A deferred
            # child deletion can otherwise fire after the modal stack has unwound.
            dialog.setParent(None)

    def _set_print_rules(self, paths, expr=None, subset=0, copies=None):
        changes = {}
        for path in paths:
            old = self.print_rules.get(path, PrintRule())
            rule = replace(old, pages=old.pages if expr is None else expr,
                           copies=old.copies if copies is None else copies,
                           subset=old.subset if expr is None else subset)
            try:
                print_sequence(self._print_counts[path], rule)
            except ValueError as exc:
                raise ValueError(f"{path.name[:40]} · {exc}") from exc
            changes[path] = rule
        self.print_rules.update(changes)
        self._refresh()

    def _print_password(self):
        row = self.table.currentRow()
        if row < 0 or self._paths[row].suffix.lower() not in (".pdf", ".ai"):
            self.status.setText("请选择一份需要密码的 PDF 或 PDF 兼容 AI。")
            return
        path = self._paths[row]
        password, ok = QInputDialog.getText(self, "文档密码", path.name[:60], QLineEdit.EchoMode.Password)
        if ok:
            self.print_passwords[path] = password
            self._count_cache.pop(path, None)
            self._refresh()

    def _refresh(self):
        known = set(self._paths)
        for mapping in (self.print_rules, self.print_passwords, self._count_cache):
            for key in list(mapping):
                if key not in known:
                    del mapping[key]
        self.total.setText(f"共 {len(self._paths)} 张待处理图片" if self.mode in ("convert", "orient")
                           else f"已添加 {len(self._paths)} 个文件")
        self.table.setRowCount(len(self._paths))
        printing = self.mode == "print"
        renaming = self.mode == "rename"
        self.table.setColumnCount(4 if printing else 3 if renaming else 2)
        if printing:
            self.table.setHorizontalHeaderLabels(["文件名", "页数", "份数", "打印范围"])
        elif renaming:
            self.table.setHorizontalHeaderLabels(["原文件名", "预览", "结果"])
        else:
            self.table.setHorizontalHeaderLabels(["文件名", "所在文件夹"])
        header = self.table.horizontalHeader()
        for col in range(self.table.columnCount()):
            header.setSectionResizeMode(col, QHeaderView.ResizeMode.ResizeToContents
                                         if (printing and col in (1, 2)) or (renaming and col == 2)
                                         else QHeaderView.ResizeMode.Stretch)
        self._print_counts.clear()
        self._print_errors.clear()
        self.print_info.clear()
        for i, path in enumerate(self._paths):
            titles = (path.name, path.name, "") if renaming else (path.name, str(path.parent))
            if printing:
                rule = self.print_rules.get(path, PrintRule())
                try:
                    self._print_counts[path] = self._page_count(path)
                    pages = str(self._print_counts[path])
                except Exception as exc:
                    self._print_errors[path] = str(exc)
                    self.print_passwords.pop(path, None)
                    pages = "—"
                label = (rule.pages or "全部") + ("", " · 奇数页", " · 偶数页")[rule.subset]
                titles = (path.name, pages, str(rule.copies), label)
            for j, title in enumerate(titles):
                item = QTableWidgetItem(title)
                item.setToolTip(self._print_errors.get(path, title if j == 3 else str(path)))
                if path in self._print_errors:
                    item.setForeground(self.conflict_color)
                self.table.setItem(i, j, item)
        self.submit.setEnabled(bool(self._paths))
        self.preview.setEnabled(bool(self._paths))
        self._toggle_thumbnails()
        self._preview_names()
        self._print_total()
        if printing:
            self._sync_targets()


    def _plan(self):
        if any(self._is_cache(base) for base in {path.parent for path in self._paths}):
            raise ValueError("请先移除临时预览或编辑文件，再使用批量改名。")
        return rename_plan(self._paths, self.template.text() or "*", self.start.value(), self.digits.value(),
                           self.step.value(), self.find.text(), self.repl.text(), self.case.currentIndex(),
                           self.extension.currentIndex(), self.insert.text() if self.insert_enabled.isChecked() else "",
                           self.position.value(), self.delete_count.value() if self.delete_enabled.isChecked() else 0,
                           self.resolve.isChecked(), self.sequence.currentIndex(),
                           self.new_extension.text().strip() if self.override_ext.isChecked() else "", prefix=self.prefix.text(),
                           suffix=self.postfix.text(), delete_at=self.delete_at.value(),
                           remove_text=self.remove_text.text(), pad=self.pad.isChecked())

    def _preview_names(self):
        if self.mode != "rename" or not self._paths:
            return
        for i, src in enumerate(self._paths):
            self.table.item(i, 0).setText(src.name)
            self.table.item(i, 0).setToolTip(str(src))
        try:
            plan = self._plan()
        except (OSError, ValueError) as exc:
            self.submit.setEnabled(False)
            self.status.setText(str(exc)[:110])
            for i in range(len(self._paths)):
                self.table.item(i, 1).setText("—")
                self.table.item(i, 1).setToolTip(str(exc))
                self.table.item(i, 2).setText("规则无效")
            return
        changed = False
        for i, (src, dest) in enumerate(plan.items()):
            item = self.table.item(i, 1)
            item.setText(dest.name)
            item.setToolTip(str(dest))
            item.setForeground(self.preview_color)
            modified = src.name != dest.name
            self.table.item(i, 2).setText("待改名" if modified else "不变")
            changed |= modified
        targets = {}
        sources = {_key(src) for src in plan}
        conflicts = set()
        for i, dest in enumerate(plan.values()):
            key = _key(dest)
            if key in targets:
                conflicts.update((targets[key], i))
            elif key not in sources and os.path.lexists(dest):
                conflicts.add(i)
            targets[key] = i
        for i in conflicts:
            item = self.table.item(i, 1)
            item.setForeground(self.conflict_color)
            item.setToolTip("文件名冲突，请修改规则或开启自动解决。")
            self.table.item(i, 2).setText("冲突")
        self.submit.setEnabled(changed and not conflicts)
        self.status.setText(f"有 {len(conflicts)} 项冲突，请修改规则或开启自动解决。" if conflicts
                            else "请核对右侧改名预览。" if changed else "请设置命名规则或替换、增删文字。")

    def _rename(self):
        plan = self._plan()
        verify_plan(plan)
        changed = {a: b for a, b in plan.items() if str(a) != str(b)}
        if not changed:
            raise ValueError("文件名没有变化。")
        sample = "\n".join(f"{a.name} → {b.name}" for a, b in list(changed.items())[:3])
        prompt = (f"即将原地改名 {len(changed)} 个文件，保留 {len(plan)-len(changed)} 个文件名。"
                  f"\n改名记录会写入 {next(iter(changed)).parent}。\n\n{sample}")
        if self.new_extension.text().strip():
            prompt += "\n\n修改扩展名不会转换图片格式，可能导致其他程序无法打开。"
        if QMessageBox.question(self, "核对改名", prompt,
                                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                                QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
            return
        identities = {b: fingerprint(a) for a, b in changed.items()}
        log = rename_files(changed)
        self._undo.append(({b: a for a, b in changed.items()}, identities, self.renamed))
        origins = {Path(v): k for k, v in self.renamed.items()}
        current = {k: str(changed.get(Path(v), v)) for k, v in self.renamed.items()}
        current.update({str(a): str(b) for a, b in changed.items() if a not in origins})
        self.renamed = {k: v for k, v in current.items() if k != v}
        self.changed_originals = {changed.get(p, p) for p in self.changed_originals}
        self.print_rules = {changed.get(p, p): item for p, item in self.print_rules.items()}
        self._paths = list(plan.values())
        self._outputs = [log]
        self.show_dir.show()
        self.undo.show()
        self._refresh()
        for i, (src, dest) in enumerate(plan.items()):
            self.table.item(i, 0).setText(src.name)
            self.table.item(i, 0).setToolTip(str(src))
            self.table.item(i, 1).setText(dest.name)
            self.table.item(i, 1).setToolTip(str(dest))
            self.table.item(i, 1).setForeground(self.preview_color)
            self.table.item(i, 2).setText("成功" if src in changed else "不变")
        self.submit.setEnabled(False)
        self.status.setText(f"成功 {len(changed)}，失败 0，未更改 {len(plan)-len(changed)}。改名记录保存在输出目录。")

    def _undo_rename(self):
        try:
            reverse, identities, mapping = self._undo[-1]
            for path, expected in identities.items():
                if fingerprint(path) != expected:
                    raise ValueError(f"文件已变更，无法安全撤销。\n{path}")
            rename_files(reverse)
            self._paths = [reverse.get(p, p) for p in self._paths]
            self.changed_originals = {reverse.get(p, p) for p in self.changed_originals}
            self.print_rules = {reverse.get(p, p): item for p, item in self.print_rules.items()}
            self._undo.pop()
            self.renamed = mapping
            self.undo.setVisible(bool(self._undo))
            self._refresh()
            undone = set(reverse.values())
            for i, path in enumerate(self._paths):
                if path in undone:
                    self.table.item(i, 2).setText("已撤销")
            self.status.setText("已撤销上一次改名。")
        except Exception as exc:
            _message(self, exc)

    def _options(self):
        if self.mode == "orient":
            return Convert(self.orient_format.currentText(), quality=96, only_oriented=True)
        if self.mode == "convert":
            is_logo = self.stamp.currentIndex() == 1
            if self._logo_page and not self.mark.text().strip():
                raise ValueError("请选择水印图片，再预览或添加水印。")
            if self._text_page and not self.mark.text().strip():
                raise ValueError("请输入水印文字，再预览或添加文字。")
            if (self.preserve_animation.isChecked()
                    and self.format.currentText() not in ANIMATED_OUTPUTS | {ORIGINAL, "TIFF"}):
                raise ValueError("保留动画时，请将格式改为 GIF、PNG（APNG）或 WebP。")
            kb = self.max_kb.value() if self.max_kb.isEnabled() else 0
            return Convert(self.format.currentText(), self.quality.value(), kb,
                           self.size_mode.currentIndex(), self.width_px.value(), self.height_px.value(),
                           self.percent.value(), self.rotation.currentIndex()*90, self.flip.currentIndex(),
                           "" if is_logo else self.mark.text(), self.mark.text() if is_logo else "",
                           self.anchor.currentIndex(), self.opacity.value(), self.mark_width.value(),
                           self.suffix.text(), self._font.toString(), self._ink,
                           self.preserve_animation.isChecked(), self.only_oriented.isChecked(),
                           logo_scale=self.logo_scale.value() if self._logo_page else None)
        if self.mode == "pdf":
            ext = ".pdf"
            options = dict(paper=self.paper.currentIndex(), dpi=self.dpi.value(), quality=self.pdf_quality.value())
        elif self.mode == "gif":
            ext = ".gif"
            options = dict(width=self.gw.value(), height=self.gh.value(), interval=self.delay.value(),
                           loop=self.loop.value(), bg=self._color)
        else:
            ext = FORMATS[self.collage_format.currentText()]
            options = dict(cols=self.cols.value(), width=self.cw.value(), height=self.ch.value(),
                           gap=self.gap.value(), bg=self._color, layout=self.layout_mode.currentIndex(),
                           fill=self.fit.isChecked() and self.fit.isEnabled())
        name = check_name(self.filename.text().strip())
        if name.lower().endswith(ext):
            name = name[:-len(ext)]
        return check_name(name + ext), options

    def _preview(self):
        try:
            title = "预览"
            if self.mode == "collage":
                image = collage(self._paths, lambda: None, **self._options()[1])
            else:
                path = self._paths[max(0, self.table.currentRow())]
                opt = self._options()
                image, opt = _preview_image(path, opt)
                if opt.preserve_animation:
                    title = "首帧 · 编码前预览"
                else:
                    with io.BytesIO() as buf:
                        encode(image, opt, buf)
                        with Image.open(buf) as result:
                            image = result.convert("RGBA")
            dlg = QDialog(self)
            dlg.setWindowTitle(f"{title} · {image.width} × {image.height}")
            image.thumbnail((900, 600))
            view = QLabel()
            view.setPixmap(QPixmap.fromImage(qimage(image)))
            QVBoxLayout(dlg).addWidget(view)
            dlg.exec()
        except Exception as exc:
            _message(self, exc)

    def _choose_printer(self):
        choices = ["系统默认打印机", *QPrinterInfo.availablePrinterNames()]
        current = choices.index(self.printer_name) if self.printer_name in choices else 0
        name, selected = QInputDialog.getItem(self, "选择打印机", "可用打印机", choices, current, False)
        if selected and name in choices:
            self.printer_name = name if name != choices[0] else ""
            self.printer_button.setText(QFontMetrics(self.printer_button.font()).elidedText(
                name, Qt.ElideMiddle, max(140, self.printer_button.width()-24)))
            self.printer_button.setToolTip(name + " · 设备属性可在最终打印窗口中设置")

    def _apply_print_options(self, printer):
        printer.setResolution((150, 300, 600)[self.print_quality.currentIndex()])
        printer.setPageOrientation((QPageLayout.Orientation.Portrait, QPageLayout.Orientation.Landscape)[self.print_direction.currentIndex()])
        printer.setPageSize(QPageSize(getattr(QPageSize.PageSizeId, self.print_size.currentText())))
        printer.setCopyCount(self.print_copies.value())
        printer.setCollateCopies(self.print_order.currentIndex() == 0)
        printer.setColorMode((QPrinter.ColorMode.Color, QPrinter.ColorMode.GrayScale)[self.print_color.currentIndex()])
        duplex = self.print_duplex.currentIndex()
        if duplex:
            printer.setDuplex((QPrinter.DuplexMode.DuplexNone, QPrinter.DuplexMode.DuplexLongSide,
                               QPrinter.DuplexMode.DuplexShortSide)[duplex-1])

    def _print(self):
        self._refresh()
        if not self.submit.isEnabled():
            raise ValueError(self.print_info.text())
        printer = QPrinter(QPrinter.PrinterMode.HighResolution)
        if self.printer_name:
            if self.printer_name not in QPrinterInfo.availablePrinterNames():
                raise ValueError("选定的打印机已不可用，请重新选择。")
            printer.setPrinterName(self.printer_name)
            if not printer.isValid() or printer.printerName() != self.printer_name:
                raise ValueError("无法使用选定的打印机，请重新选择。")
        self._apply_print_options(printer)
        preview = QPrintPreviewDialog(printer, self)
        preview.setWindowTitle("排版打印预览")
        preview.resize(890, 680)
        errors = []

        def paint(device):
            try:
                self._render_pages(device)
            except Exception as exc:
                errors.append(exc)
                from PySide6.QtCore import QTimer
                QTimer.singleShot(0, preview.reject)
        preview.paintRequested.connect(paint)
        preview.exec()
        if errors:
            raise errors[0]

    def _execute(self):
        if self._job or not self._paths:
            return
        try:
            if self.mode == "rename":
                self._rename()
                return
            if self.mode == "print":
                self._print()
                return
            folder = Path(self.folder.text().strip())
            if self.mode == "orient" and self.orient_write.isChecked():
                if any(self._is_cache(path.parent) for path in self._paths):
                    raise ValueError("临时预览和编辑文件不能写回。请另存后打开。")
                options = {p: fingerprint(p) for p in self._paths}
                summary = "\n".join(str(p) for p in self._paths[:3])
                prompt = (f"即将检查 {len(options)} 个文件，只写回需要转正的照片。\n"
                          "会重新编码、移除 EXIF，在原目录保留 .original.bak 备份。"
                          "中途取消不会撤销已经完成的写回。\n\n" + summary)
                if QMessageBox.question(self, "确认批量写回原图", prompt,
                                        QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
                    return
            else:
                if not folder.is_absolute():
                    raise ValueError("请指定输出文件夹的完整路径。")
                if self._is_cache(folder):
                    raise ValueError("临时预览和编辑缓存会在关闭后清除。请将结果导出到其他文件夹。")
                options = self._options()
            self._job = _Export(self, self.mode, self._paths.copy(), folder, options)
            self.progress.setRange(0, len(self._paths))
            self.progress.setValue(0)
            self.progress.show()
            self.show_dir.hide()
            self.body.setEnabled(False)
            self.submit.setEnabled(False)
            self.close_btn.setText("取消处理")
            self.status.setText("正在处理…")
            self.status.setToolTip("")
            self._job.progress.connect(self.progress.setValue)
            self._job.detail.connect(self.status.setText)
            self._job.finished.connect(self._finished)
            self._job.start()
        except Exception as exc:
            _message(self, exc)

    def _finished(self):
        job, self._job = self._job, None
        job.wait()
        self.body.setEnabled(True)
        self.submit.setEnabled(True)
        self.close_btn.setEnabled(True)
        self.close_btn.setText("关闭")
        self.progress.hide()
        self._outputs = job.outputs
        self.show_dir.setVisible(bool(job.outputs))
        label = "已取消" if job.cancelled else "处理结束"
        if job.skipped:
            label += f"，跳过 {job.skipped} 张无需转正的图片"
        if job.notes:
            label += f"，{len(job.notes)} 条提示（悬停查看）"
            self.status.setToolTip("\n".join(job.notes[:10]))
        self.changed_originals.update(job.changed_originals)
        verb = "备份并写回" if job.changed_originals else "导出"
        self.status.setText(f"{label}，{verb} {len(job.outputs)} 个文件，失败 {len(job.errors)}。")
        job.deleteLater()
        if job.errors:
            _message(self, "\n".join(job.errors))

    def reject(self):
        if self._job:
            self._job.requestInterruption()
            self.status.setText("正在结束当前文件，已完成的文件会保留。")
            self.close_btn.setEnabled(False)
        else:
            super().reject()

    def closeEvent(self, event):
        if self._job:
            self.reject()
            event.ignore()
        else:
            super().closeEvent(event)

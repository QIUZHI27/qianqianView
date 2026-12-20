"""Image loading, frame navigation and checked writes."""

import io
import os
import re
import tempfile
from pathlib import Path
from PIL import Image, ImageOps, ExifTags
from PySide6.QtCore import Qt, QSize
from PySide6.QtGui import QImage, QPainter
from PySide6.QtSvg import QSvgRenderer
import pillow_heif
import formats

pillow_heif.register_heif_opener()
RAW = set(
    "3fr arw cr2 cr3 crw dcr dng erf kdc mef mos mrw nef nrw orf pef raf raw rw2 rwl sr2 srf srw x3f".split()
)
FORMATS = RAW | formats.EXTRA | set(
    "jpg jpe jpeg jfif png apng bmp gif tif tiff webp avif heic heif ico icns cur dib tga dds psd pcx ppm pgm pbm pnm pfm j2k jp2 jpc jpf jpx j2c sgi ras xbm xpm mpo svg emf wmf qoi".split()
)
WRITERS = {
    "png": "PNG",
    "jpg": "JPEG",
    "jpeg": "JPEG",
    "webp": "WEBP",
    "bmp": "BMP",
    "gif": "GIF",
    "tif": "TIFF",
    "tiff": "TIFF",
    "avif": "AVIF",
    "ico": "ICO",
    "heic": "HEIF",
    "jp2": "JPEG2000",
}
DESIGN_TYPES = frozenset(("千千看图设计", "lumadesign"))
FILTER = (
    "图片与文档 ("
    + " ".join("*." + s for s in sorted(FORMATS | {"pdf", "ai", "ofd", "千千看图设计"}))
    + ");;所有文件 (*)"
)


def suffix(path):
    return Path(path).suffix[1:].lower()


def natural(s):
    return [
        int(x) if i % 2 else x
        for i, x in enumerate(re.split(r"(\d+)", str(s).casefold()))
    ]


def folder_files(folder, key=0, reverse=False):
    with os.scandir(folder) as items:
        rows = [
            item for item in items if suffix(item.name) in FORMATS and item.is_file()
        ]

    def order(f):
        if key == 1:
            return f.stat().st_mtime, natural(f.name)
        if key == 2:
            return f.stat().st_size, natural(f.name)
        if key == 3:
            return suffix(f.name), natural(f.name)
        return natural(f.name)

    return [f.path for f in sorted(rows, key=order, reverse=reverse)]


def qimage(im):
    if im.mode != "RGBA":
        im = im.convert("RGBA")
    return QImage(
        im.tobytes(), im.width, im.height, im.width * 4, QImage.Format_RGBA8888
    ).copy()


def pillow(qim):
    q = qim.convertToFormat(QImage.Format_RGBA8888)
    if q.isNull():
        raise ValueError("读取图片失败")
    return Image.frombytes("RGBA", (q.width(), q.height()), q.constBits().tobytes())


def svg(path, small=False):
    render = QSvgRenderer(str(path))
    if not render.isValid():
        raise ValueError("SVG 无效")
    size = render.defaultSize()
    if not size.isValid() or size.isEmpty():
        size = QSize(512, 512)
    limit = 160 if small else 8192
    if max(size.width(), size.height()) > limit:
        size.scale(limit, limit, Qt.KeepAspectRatio)
        size = size.expandedTo(QSize(1, 1))
    img = QImage(size, QImage.Format_RGBA8888)
    img.fill(Qt.transparent)
    p = QPainter(img)
    render.render(p)
    p.end()
    return pillow(img)


def raw(path, full):
    import rawpy

    with rawpy.imread(str(path)) as r:
        if not full:
            try:
                thumb = r.extract_thumb()
                if thumb.format == rawpy.ThumbFormat.JPEG:
                    return Image.open(io.BytesIO(thumb.data))
                return Image.fromarray(thumb.data)
            except (
                rawpy.LibRawNoThumbnailError,
                rawpy.LibRawUnsupportedThumbnailError,
            ):
                pass
        return Image.fromarray(r.postprocess(use_camera_wb=True, half_size=not full))


def open_image(path, full=True):
    ext = suffix(path)
    if ext in ("svg", "svgz"):
        return svg(path, not full)
    if ext in RAW:
        return raw(path, full)
    if ext in formats.CODECS:
        return formats.extra_image(path, ext)
    if ext == "wbmp":
        return formats.bitmap(path)
    if ext == "pfm":
        return formats.floatmap(path)
    if ext == "psb":
        return formats.photoshop_preview(path, full)
    try:
        return Image.open(path)
    except (Image.UnidentifiedImageError, OSError, SyntaxError):
        if ext == "psd":
            return formats.photoshop_preview(path, full)
        raise


def stamp(path):
    s = Path(path).stat()
    return s.st_mtime_ns, s.st_size, s.st_ino


class Photo:
    def __init__(self, path, auto_rotate=True, full=True, color=True):
        self.color = color
        self.path = str(path)
        self.source_stamp = stamp(path)
        self.auto_rotate = auto_rotate
        self.reader = open_image(path, full)
        try:
            self.frames = getattr(self.reader, "n_frames", 1)
            self.animated = self.frames > 1 and self.reader.format in (
                "GIF",
                "WEBP",
                "PNG",
                "AVIF",
            )
            self.kind = self.reader.format or suffix(path).upper()
            if suffix(path) in RAW and not full:
                self.kind = suffix(path).upper() + " 预览"
            self.exif = {}
            try:
                tags = self.reader.getexif()
                for part in (tags, tags.get_ifd(ExifTags.IFD.Exif)):
                    self.exif.update(
                        {
                            ExifTags.TAGS.get(k, str(k)): str(v)[:180]
                            for k, v in part.items()
                            if not isinstance(v, bytes)
                        }
                    )
            except Exception:
                pass
            self.frame(0)
        except Exception:
            self.close()
            raise

    def frame(self, index):
        if self.frames > 1:
            self.reader.seek(index)
        self.index = index
        img = self.reader
        if self.auto_rotate and not self.animated and img.getexif().get(274, 1) != 1:
            img = ImageOps.exif_transpose(img)
        self.image, self.color_status = formats.managed(img, self.color)
        self.delay = max(20, int(self.reader.info.get("duration") or 100))
        return self.image

    def close(self):
        self.reader.close()


def thumbnail(path, bounds=(168, 126)):
    try:
        with open_image(path, False) as im:
            im.draft("RGB", bounds)
            if im.getexif().get(274, 1) != 1:
                im = ImageOps.exif_transpose(im)
            im.thumbnail(bounds, Image.Resampling.BILINEAR)
            return qimage(formats.managed(im)[0])
    except Exception:
        return QImage()


def resize_filter(source, target):
    """Avoid ringing around high-contrast edges during large reductions."""
    if all(t * 4 <= s for s, t in zip(source, target)):
        return Image.Resampling.BILINEAR
    return Image.Resampling.LANCZOS


def encode(img, ext, quality=92):
    if ext not in WRITERS:
        raise ValueError("请使用支持的导出格式")
    fmt = WRITERS[ext]
    stream = io.BytesIO()
    if fmt in ("JPEG", "BMP"):
        bg = Image.new("RGB", img.size, "white")
        bg.paste(img, mask=img.getchannel("A") if "A" in img.getbands() else None)
        img = bg
    opts = {"quality": quality} if fmt in ("JPEG", "WEBP", "HEIF", "AVIF") else {}
    if fmt == "TIFF":
        opts["compression"] = "tiff_deflate"
    # Do not propagate GPS or stale orientation to exported copies.
    if fmt == "PNG" and "transparency" in img.info and img.mode in ("P", "L", "RGB"):
        out = img.convert("RGBA")
    else:
        out = img.copy()
    out.info.clear()
    if fmt == "PNG":
        # The viewer normalizes even opaque images to RGBA.  An alpha channel
        # may be discarded only when every pixel is fully opaque.
        if out.mode == "RGBA" and out.width * out.height <= 2_000_000:
            if out.getextrema()[3] == (255, 255):
                out = out.convert("RGB")
        if out.width * out.height <= 262144:
            opts["optimize"] = True
    out.save(stream, format=fmt, **opts)
    return stream.getvalue()


def unique(path):
    p = Path(path)
    n = 1
    while p.exists():
        p = Path(path).with_stem(Path(path).stem + "_" + str(n))
        n += 1
    return str(p)


def write_checked(path, data, replace=False):
    p = Path(path)
    fd, temp = tempfile.mkstemp(dir=p.parent, suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        with Image.open(temp) as check:
            check.load()
        if replace:
            os.replace(temp, p)
        elif os.name == "nt":
            os.rename(temp, p)
        else:
            os.link(temp, p)
    finally:
        Path(temp).unlink(missing_ok=True)

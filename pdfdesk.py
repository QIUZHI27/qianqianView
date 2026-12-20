"""Offline PDF reader. All PDFium access stays on the Qt GUI thread."""
from __future__ import annotations

import hashlib
import json
import math
import re
import shutil
import tempfile
from contextlib import closing, contextmanager
from functools import wraps
from html import escape
from itertools import pairwise
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

import pypdfium2 as pdfium
import pypdfium2.raw as raw
import pdfnotes
import pdfsave
from localdata import OFD_PREFIX, PRODUCT, SCRATCH_PREFIXES
from pypdf import PdfReader, PdfWriter
from pypdf.annotations import Highlight, Text
from pypdf.generic import ArrayObject, FloatObject, NameObject, TextStringObject
from PySide6.QtCore import (
    QByteArray, QBuffer, QEventLoop, QIODevice, QPoint, QPointF, QRectF, QSettings, QSize, Qt, QTimer, QUrl,
)
from PySide6.QtGui import (
    QAction, QColor, QDesktopServices, QIcon, QImage, QPainter, QPen, QPixmap, QTextCursor, QTransform,
)
from PySide6.QtPrintSupport import QAbstractPrintDialog, QPrintDialog, QPrinter
from PySide6.QtWidgets import (
    QApplication, QComboBox, QDialog, QFileDialog, QGraphicsScene, QGraphicsView, QHBoxLayout,
    QDockWidget, QInputDialog, QLabel, QLineEdit, QListWidget, QListWidgetItem, QMainWindow, QPlainTextEdit,
    QMenu, QMessageBox, QProgressBar, QProgressDialog, QPushButton, QSpinBox, QSplitter, QTabWidget, QToolBar,
    QToolButton, QVBoxLayout, QWidget,
)

ZOOM_STEPS = (25, 50, 85, 100, 115, 125, 150, 200, 400)
ZOOM_LABELS = {"actual": "实际大小", "page": "适合页面", "width": "适合宽度"}
TONE_LABELS = {"默认": "默认经典", "护眼绿": "绿色护眼", "夜间": "夜间模式", "羊皮纸": "羊皮纸"}
POINT_TO_DIP = 96 / 72
READER_STYLE = """
QToolBar#pdfBar, QWidget#pdfRail, QTabWidget#pdfSide, QStatusBar {
    border:0; background:#f6f9fc; color:#273647; }
QToolBar#pdfBar {padding:4px; spacing:2px;}
QToolBar#pdfBar::separator {background:#c2ccd7; width:1px; margin:5px;}
#pdfSide QWidget#pdfPanel {background:#fff;}
#pdfBar QToolButton, #pdfRail QToolButton, #pdfSide QToolButton {
    color:#253342; border:1px solid transparent; background:transparent; border-radius:3px; padding:4px 6px; }
#pdfBar QToolButton:hover, #pdfRail QToolButton:hover, #pdfSide QToolButton:hover {background:#e3effc;}
#pdfBar QToolButton:checked {background:#ffe589; border-color:#dfbf57;}
#pdfBar QToolButton:disabled, #pdfSide QToolButton:disabled {color:#8d98a8;}
#pdfBar QToolButton[popup="true"] {padding-right:15px;}
#pdfBar QToolButton::menu-indicator {subcontrol-position:right center; right:2px;}
#pdfBar QToolButton#qt_toolbar_ext_button {padding:0; border:0; background:#dbe7f7;}
#pdfBar QLabel, #pdfSide QLabel, QStatusBar QLabel {color:#384858; background:transparent;}
#pdfBar QSpinBox, #pdfBar QLineEdit, #pdfBar QComboBox, #pdfSide QComboBox {
    color:#263748; background:#fff; border:1px solid #bac6d2; padding:3px; }
#pdfBar QComboBox QLineEdit {border:0; padding:0;}
#pdfBar QComboBox QAbstractItemView, #pdfSide QComboBox QAbstractItemView,
#pdfSide QListWidget {background:white; color:#263748; outline:0; border:0;
    selection-background-color:#e3effc; selection-color:#164589;}
#pdfSide QListWidget::item {padding:3px;}
#pdfSide QListWidget::item:selected, #pdfRail QToolButton:checked {background:#dfeeff; color:#194b96;}
QTabWidget#pdfSide::pane {border:0;}
QSplitter#pdfSplit::handle {background:#e0e4e9;}
QMenu {background:#fff; color:#263748; padding:4px 0; border:1px solid #c4ced9;}
QMenu::item {padding:5px 24px;}
QMenu::item:selected {background:#e3effc;}
QMenu::item:disabled {color:#8d98a8;}
QMenu::separator {background:#d7dce2; height:1px; margin:3px;}
"""


def parse_pages(spec: str, total: int) -> list[int]:
    """Convert an ordered, 1-based range expression into 0-based page numbers."""
    pages, seen = [], set()
    for part in spec.replace("，", ",").split(","):
        m = re.fullmatch(r"\s*([0-9]+)(?:\s*[-–]\s*([0-9]+))?\s*", part)
        if not m:
            raise ValueError("请输入页码或范围，例如 1,3-5,8")
        a, b = int(m[1]), int(m[2] or m[1])
        if not (1 <= a <= total and 1 <= b <= total):
            raise ValueError(f"页码应在 1 到 {total} 之间")
        step = 1 if a <= b else -1
        for number in range(a, b + step, step):
            if number in seen:
                raise ValueError(f"第 {number} 页重复，请检查范围")
            seen.add(number)
            pages.append(number - 1)
    return pages


def _checked_output(path, preview_dir=None):
    """Avoid folders deleted when this or another preview window closes."""
    dest = Path(path).resolve()
    temporary = Path(tempfile.gettempdir()).resolve()
    if dest.is_relative_to(temporary):
        parts = dest.relative_to(temporary).parts
        if parts and parts[0].casefold().startswith(SCRATCH_PREFIXES):
            raise ValueError("该临时目录会在窗口关闭后清理，请另选保存位置。")
    if preview_dir is not None and dest.is_relative_to(preview_dir):
        raise ValueError("OFD 预览目录会在窗口关闭后清理，请另选保存位置。")
    return dest


@contextmanager
def new_file(path: Path):
    """Exclusive creation protects inputs even when the destination is an alias."""
    _checked_output(path)
    try:
        stream = path.open("xb")
    except FileExistsError:
        raise FileExistsError(f"文件已存在，请换个名称以保留原文件。\n{path}") from None
    try:
        with stream:
            yield stream
    except BaseException:
        path.unlink(missing_ok=True)
        raise


def compose_pdf(destination: Path, sources, rotation=0):
    """Write selected pages from each (path, indices or None) in order."""
    with PdfWriter() as writer:
        for path, pages in sources:
            with PdfReader(path) as reader:
                if reader.is_encrypted:
                    raise ValueError(f"暂不支持重排加密 PDF 的页面。\n{path.name}")
                writer.append(reader, pages=pages)
        if not writer.pages:
            raise ValueError("至少需要一页内容")
        writer.add_metadata({"/Creator": PRODUCT})
        if rotation:
            for page in writer.pages:
                page.rotate(rotation)
        with new_file(destination) as output:
            writer.write(output)


def save_annotated(source, destination, notes, bookmarks, rotation=0, *, changes=None):
    if not (notes or bookmarks or rotation or changes):
        with source.open("rb") as inp, new_file(destination) as out:
            shutil.copyfileobj(inp, out)
        return
    with PdfReader(source) as reader, PdfWriter() as writer:
        if reader.is_encrypted:
            raise ValueError("暂不支持将批注写入加密 PDF，请保留本地批注")
        writer.clone_document_from_reader(reader)
        pdfnotes.apply_edits(writer, changes)
        for index, title in sorted(bookmarks.items()):
            writer.add_outline_item(title=title, page_number=index)
        for index, kind, bounds, text in notes:
            x0, y0, x1, y1 = bounds
            if kind == "笔记":
                annotation = Text(rect=tuple(bounds), text=text)
            else:
                quad = ArrayObject(FloatObject(x) for x in (x0, y1, x1, y1, x0, y0, x1, y0))
                annotation = Highlight(rect=tuple(bounds), quad_points=quad, printing=True,
                                       highlight_color="168363" if kind == "下划线" else "ffda45")
                if kind == "下划线":
                    annotation[NameObject("/Subtype")] = NameObject("/Underline")
                if text:
                    annotation[NameObject("/Contents")] = TextStringObject(text)
            writer.add_annotation(index, annotation)
        if rotation:
            for page in writer.pages:
                page.rotate(rotation)
        with new_file(destination) as output:
            writer.write(output)


def render_page(doc, index, scale, rotation=0, *, preview=False) -> QImage:
    """Bound raster memory. Oversized exports must never silently change DPI."""
    with closing(doc[index]) as page:
        w, h = page.get_size()
        if not all(math.isfinite(x) and x > 0 for x in (w, h, scale)):
            raise ValueError(f"第 {index + 1} 页尺寸无效")
        limit = 12_000_000 if preview else 70_000_000
        maximum = min(math.sqrt(limit / (w * h)), 30000 / max(w, h))
        if not preview and scale > maximum:
            raise ValueError(f"第 {index + 1} 页过大，请降低导出分辨率")
        scale = min(scale, maximum)
        with closing(page.render(scale=scale, rotation=rotation, draw_annots=True)) as bmp:
            # Detach the image before PDFium releases its pixel buffer.
            image = QImage(bmp.buffer, bmp.width, bmp.height, bmp.stride,
                           QImage.Format.Format_BGR888).copy()
        if image.isNull():
            raise ValueError(f"无法渲染第 {index + 1} 页")
        image.setDotsPerMeterX(round(scale * 72 / 0.0254))
        image.setDotsPerMeterY(image.dotsPerMeterX())
        return image


def export_image(doc, index, destination, dpi=144, rotation=0):
    image = render_page(doc, index, dpi / 72, rotation)
    data = QByteArray()
    buffer = QBuffer(data)
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    kind = destination.suffix[1:].upper()
    if kind not in ("PNG", "JPG", "JPEG") or not image.save(buffer, kind, 95):
        raise ValueError("请使用 PNG 或 JPEG 图片格式")
    buffer.close()
    with new_file(destination) as output:
        output.write(data)


def page_text(doc, index):
    with closing(doc[index]) as page, closing(page.get_textpage()) as tp:
        return tp.get_text_bounded().replace("\r\n", "\n")


def _clean_text(value):
    return re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]", "", value)


def _read_content(doc, index, rotation, recognize, *, scan_all=False):
    """Return text, optional detached raster and OCR ranges in display orientation."""
    text = "" if scan_all and recognize else _clean_text(page_text(doc, index))
    if text.strip() or recognize is None:
        return text, None, ()
    image = render_page(doc, index, 3, rotation, preview=True)
    result = recognize(image, index)
    # Plain-text callbacks are still supported, without guessing any coordinates.
    value, regions = result if isinstance(result, tuple) else (result, ())
    text = _clean_text(value)
    return text, image, regions if text == value else ()


def export_text(doc, pages, destination, rotation=0, *, recognize=None):
    if not raw.FPDF_GetDocPermissions(doc) & 0x10:
        raise PermissionError("该文档未允许复制内容")
    found = 0
    with new_file(destination) as stream:
        for index in pages:
            text, _, _ = _read_content(doc, index, rotation, recognize)
            if text.strip():
                found += 1
            else:
                text = "【此页未识别到文字】" if recognize else "【此页没有文本层】"
            stream.write(f"第 {index + 1} 页\n{text}\n\n".encode("utf8"))
        if not found:
            raise ValueError("没有识别到文字，请检查页面方向和清晰度。" if recognize
                             else "未找到文本层。可选择“自动识别扫描页”后再试。")
    return found


class DocumentExport(QDialog):
    """Keep PDFium on the GUI thread and send only detached pixels to the GPU job."""
    def __init__(self, parent, pages, title):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setWindowModality(Qt.WindowModality.ApplicationModal)
        self.setMinimumWidth(370)
        self.pages = pages
        self.cancelled = False
        self.attempts = self.matches = 0
        self.label = QLabel(title)
        self.progress = QProgressBar()
        self.progress.setRange(0, len(pages))
        self.cancel = QPushButton("取消")
        self.cancel.clicked.connect(self.reject)
        box = QVBoxLayout(self)
        box.addWidget(self.label)
        box.addWidget(self.progress)
        box.addWidget(self.cancel, alignment=Qt.AlignmentFlag.AlignRight)

    def reject(self):
        # Keep the owner disabled until the active inference has finished.
        self.cancelled = True
        self.cancel.setEnabled(False)
        self.label.setText("正在取消，当前页处理结束后退出…")

    def check_cancel(self):
        if self.cancelled:
            raise InterruptedError("操作已取消，本次结果未保留。")

    def __iter__(self):
        self.show()
        for n, index in enumerate(self.pages, 1):
            self.label.setText(f"正在处理第 {index + 1} 页（{n}/{len(self.pages)}）")
            self.progress.setValue(n - 1)
            QApplication.processEvents()
            self.check_cancel()
            yield index
            self.progress.setValue(n)
            QApplication.processEvents()
            self.check_cancel()

    def recognize(self, image, index):
        from PIL import Image
        from dialogs import VisionJob

        self.label.setText(f"本机 GPU 正在识别第 {index + 1} 页的文字…")
        QApplication.processEvents()
        self.check_cancel()
        self.attempts += 1
        pixels = image.convertToFormat(QImage.Format.Format_RGB888)
        job = VisionJob(self)
        job.cutout = False
        job.regions = []
        job.image = Image.frombytes("RGB", (pixels.width(), pixels.height()), bytes(pixels.constBits()),
                                    "raw", "RGB", pixels.bytesPerLine())
        job.output, job.error = None, ""
        loop = QEventLoop()
        job.finished.connect(loop.quit, Qt.ConnectionType.QueuedConnection)
        job.start()
        try:
            loop.exec()
            job.wait()
            self.check_cancel()
            if job.error or job.output is None:
                raise RuntimeError(f"第 {index + 1} 页 GPU 识别失败，本次结果未保留。\n"
                                   + (job.error or "请检查本机显卡及识别模型。"))
            self.matches += bool(_clean_text(job.output).strip())
            return job.output, tuple(job.regions)
        finally:
            job.deleteLater()

    def summary(self):
        if not self.attempts:
            return ""
        return f"\n已识别 {self.attempts} 页，其中 {self.matches} 页检测到文字。请校对识别结果。"

    def __enter__(self):
        return self

    def __exit__(self, kind, value, traceback):
        self.hide()
        self.deleteLater()


def _word_section(paper=None):
    width, height = paper or (11906, 16838)
    margin = 0 if paper else 720
    orientation = "landscape" if width > height else "portrait"
    return (f'<w:sectPr><w:type w:val="nextPage"/>'
            f'<w:pgSz w:w="{width}" w:h="{height}" w:orient="{orientation}"/>'
            f'<w:pgMar w:top="{margin}" w:right="{margin}" w:bottom="{margin}" w:left="{margin}" '
            'w:header="0" w:footer="0" w:gutter="0"/></w:sectPr>')


def _paper_size(doc, index, rotation):
    """Preserve PDF points in Word twips, limiting oversized sheets to 22 inches."""
    width, height = doc.get_page_size(index)
    if rotation % 180:
        width, height = height, width
    scale = min(20, 31680 / max(width, height))
    return max(1440, round(width * scale)), max(1440, round(height * scale))


def _docx_picture(package, relationships, image, number, paper=None):
    """Fit the picture within the original sheet or the editable document margins."""
    data = QByteArray()
    buffer = QBuffer(data)
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    if not image.save(buffer, "PNG"):
        raise OSError("无法写入扫描页图片")
    buffer.close()
    filename = f"media/page-{number}.png"
    package.writestr("word/" + filename, bytes(data))
    relationships.append(
        f'<Relationship Id="rId{number}" Target="{filename}" '
        'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/image"/>')
    # 635 English Metric Units per twip. Reserve space for the line baseline.
    width, height = (paper[0] - 40, paper[1] - 100) if paper else (10200, 14800)
    scale = min(width * 635 / image.width(), height * 635 / image.height())
    cx, cy = round(image.width() * scale), round(image.height() * scale)
    return f"""<w:drawing><wp:inline distT="0" distB="0" distL="0" distR="0">
      <wp:extent cx="{cx}" cy="{cy}"/><wp:docPr id="{number}" name="第 {number} 页"/>
      <a:graphic><a:graphicData uri="http://schemas.openxmlformats.org/drawingml/2006/picture">
        <pic:pic><pic:nvPicPr><pic:cNvPr id="{number}" name="第 {number} 页"/>
        <pic:cNvPicPr/></pic:nvPicPr><pic:blipFill><a:blip r:embed="rId{number}"/>
        <a:stretch><a:fillRect/></a:stretch></pic:blipFill>
        <pic:spPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="{cx}" cy="{cy}"/></a:xfrm>
        <a:prstGeom prst="rect"><a:avLst/></a:prstGeom></pic:spPr></pic:pic>
      </a:graphicData></a:graphic></wp:inline></w:drawing>"""


def _word_table(doc, index, full_text):
    """Recover a single uniformly ruled grid only when it accounts for every glyph."""
    with closing(doc[index]) as page:
        if page.get_rotation():
            return ""
        horizontal, vertical = [], []
        for obj in page.get_objects(filter=[raw.FPDF_PAGEOBJ_PATH], max_depth=1):
            l, b, r, t = obj.get_bounds()
            if r - l > 25 and t - b < 4:
                horizontal.append(((b + t) / 2, l, r))
            elif t - b > 25 and r - l < 4:
                vertical.append(((l + r) / 2, b, t))
            if len(horizontal) > 150 or len(vertical) > 32:
                return ""
        xs = sorted({p for p, *_ in vertical})
        ys = sorted({p for p, *_ in horizontal}, reverse=True)
        if len(xs) < 3 or len(ys) < 3 or len(xs) * len(ys) > 1800:
            return ""
        if (any(abs(l - xs[0]) > 3 or abs(r - xs[-1]) > 3 for _, l, r in horizontal)
                or any(abs(b - ys[-1]) > 3 or abs(t - ys[0]) > 3 for _, b, t in vertical)
                or any(b - a < 5 for a, b in pairwise(xs))
                or any(t - b < 5 for t, b in pairwise(ys))):
            return ""
        with closing(page.get_textpage()) as tp:
            cells = [[tp.get_text_bounded(l, b, r, t).strip() for l, r in pairwise(xs)]
                     for t, b in pairwise(ys)]
    actual = "".join(text for row in cells for text in row)
    if "".join(actual.split()) != "".join(full_text.split()):
        return ""
    widths = [round(10100 * (r - l) / (xs[-1] - xs[0])) for l, r in pairwise(xs)]
    border = "".join(f'<w:{side} w:val="single" w:sz="6" w:color="546877"/>'
                     for side in ("top", "left", "bottom", "right", "insideH", "insideV"))
    grid = "".join(f'<w:gridCol w:w="{width}"/>' for width in widths)
    rows = []
    for row in cells:
        content = []
        for width, text in zip(widths, row):
            value = escape(" ".join(text.splitlines()), quote=False)
            content.append(f'<w:tc><w:tcPr><w:tcW w:w="{width}" w:type="dxa"/></w:tcPr>'
                           f'<w:p><w:r><w:t xml:space="preserve">{value}</w:t></w:r></w:p></w:tc>')
        rows.append("<w:tr>" + "".join(content) + "</w:tr>")
    return (f'<w:tbl><w:tblPr><w:tblW w:w="10100" w:type="dxa"/><w:tblBorders>{border}</w:tblBorders>'
            f'</w:tblPr><w:tblGrid>{grid}</w:tblGrid>{"".join(rows)}</w:tbl>')


def _scan_grid(image):
    """Find one high-contrast, axis-aligned grid. Missing complete edges imply merges."""
    import numpy as np
    gray = image.convertToFormat(QImage.Format.Format_Grayscale8)
    pixels = np.frombuffer(gray.constBits(), np.uint8).reshape(gray.height(), gray.bytesPerLine())
    dark = pixels[:, :gray.width()] < 170

    def rules(mask, minimum, limit):
        # A run needs to survive on a single scanline, even on a densely printed page.
        short = mask.shape[0]
        positions = []
        candidates = np.flatnonzero(mask.sum(axis=1) >= minimum)
        if len(candidates) > min(1500, short // 2):
            return []
        for pos in candidates:
            indices = np.flatnonzero(mask[pos])
            breaks = np.flatnonzero(np.diff(indices) > 3)
            lengths = indices[np.r_[breaks, -1]] - indices[np.r_[0, breaks + 1]] + 1
            if lengths.max() < minimum:
                continue
            if not positions or pos - positions[-1][1] > 2:
                positions.append([int(pos), int(pos)])
            else:
                positions[-1][1] = int(pos)
        if not 3 <= len(positions) <= limit or any(b - a > short * .025 for a, b in positions):
            return []
        return [(a + b) // 2 for a, b in positions]

    height, width = dark.shape
    ys = rules(dark, max(18, width // 6), 151)
    if not ys:
        return None
    xs = rules(dark[ys[0]:ys[-1]+1].T, max(14, (ys[-1] - ys[0]) // 5), 33)
    if not xs or len(xs) * len(ys) > 1800 or any(
            b - a < 10 for axis in (xs, ys) for a, b in pairwise(axis)):
        return None

    def edge(mask, pos, a, b):
        window = mask[max(0, pos-2):pos+3, a+3:b-2]
        ratio = window.mean(axis=1).max()
        return True if ratio >= .88 else False if ratio <= .22 else None

    horizontal = [[edge(dark, y, a, b) for a, b in pairwise(xs)] for y in ys]
    vertical = [[edge(dark.T, x, a, b) for x in xs] for a, b in pairwise(ys)]
    if (not all(horizontal[0] + horizontal[-1])
            or not all(row[0] and row[-1] for row in vertical)
            or any(None in row for row in horizontal + vertical)):
        return None

    # Collect rectangular spans only. Ambiguous internal borders are left as text.
    rows = []
    for i, edges in enumerate(vertical):
        stops = [j for j, closed in enumerate(edges) if closed]
        row = {}
        for j, end in pairwise(stops):
            above, below = horizontal[i][j:end], horizontal[i+1][j:end]
            if len(set(above)) != 1 or len(set(below)) != 1:
                return None
            if not above[0]:
                prev = rows[-1].get(j)
                if prev is None or prev[0] != end:
                    return None
                row[j] = (end, "continue", prev[2])
            else:
                row[j] = (end, "" if below[0] else "restart", [])
        rows.append(row)
    return [x / width for x in xs], [y / height for y in ys], rows


def _word_run(value, height, width):
    """Size runs in half-points with space for ascenders and CJK full-width glyphs."""
    from unicodedata import east_asian_width
    units = sum(1 if east_asian_width(c) in "WF" else .57 for c in value)
    size = max(6, min(144, round(height / 12), int(width / (10 * max(1, units)))))
    value = escape(value, quote=False)
    return ('<w:r><w:rPr><w:rFonts w:ascii="Arial" w:hAnsi="Arial" w:eastAsia="微软雅黑"/>'
            f'<w:sz w:val="{size}"/></w:rPr><w:t xml:space="preserve">{value}</w:t></w:r>')


def _word_grid(grid, runs, paper):
    """Map OCR ranges to actual Word cells. Preserve headings and footnotes separately."""
    from bisect import bisect_right
    xs, ys, rows = grid
    width, height = paper
    outside = []
    occupied = set()
    for left, top, right, bottom, value in runs:
        x, y = (left + right) / 2, (top + bottom) / 2
        if y < ys[0] or y > ys[-1]:
            outside.append((left, top, right, bottom, value))
            continue
        if not xs[0] < x < xs[-1] or not ys[0] < y < ys[-1]:
            return None  # Side-by-side material needs a more complex layout.
        i = bisect_right(ys, y) - 1
        j = max(j for j in rows[i] if xs[j] <= x)
        end, merge, contents = rows[i][j]
        if min(right, xs[end]) - max(left, xs[j]) < .8 * (right - left):
            return None  # One detected word straddles a visible cell edge.
        contents.append((value, (bottom - top) * height))
        occupied.add(id(contents))
    if len(occupied) < 2:
        return None

    coords = [round(x * width) for x in xs]
    border = "".join(f'<w:{side} w:val="single" w:sz="6" w:color="30363D"/>'
                     for side in ("top", "left", "bottom", "right", "insideH", "insideV"))
    cols = "".join(f'<w:gridCol w:w="{b-a}"/>' for a, b in pairwise(coords))
    xml = [f'<w:tbl><w:tblPr><w:tblW w:w="{coords[-1]-coords[0]}" w:type="dxa"/>'
           f'<w:tblInd w:w="{coords[0]}" w:type="dxa"/><w:tblBorders>{border}</w:tblBorders>'
           f'<w:tblLayout w:type="fixed"/></w:tblPr><w:tblGrid>{cols}</w:tblGrid>']
    for i, row in enumerate(rows):
        h = round((ys[i+1] - ys[i]) * height)
        xml.append(f'<w:tr><w:trPr><w:trHeight w:val="{h}" w:hRule="atLeast"/></w:trPr>')
        for j, (end, merge, values) in row.items():
            w = coords[end] - coords[j]
            span = f'<w:gridSpan w:val="{end-j}"/>' if end-j > 1 else ""
            if merge:
                span += f'<w:vMerge w:val="{merge}"/>'
            body = ""
            if merge != "continue":
                body = '<w:r><w:br/></w:r>'.join(_word_run(v, h0, w-220) for v, h0 in values)
            xml.append(f'<w:tc><w:tcPr><w:tcW w:w="{w}" w:type="dxa"/>{span}'
                       '<w:vAlign w:val="center"/></w:tcPr><w:p><w:pPr>'
                       f'<w:spacing w:before="0" w:after="0"/></w:pPr>{body}</w:p></w:tc>')
        xml.append('</w:tr>')
    xml.append('</w:tbl>')
    return outside, (ys[0], ys[-1], "".join(xml))


def _editable_scan(image, paper, text, regions):
    """Flow editable paragraphs and one optional table in original page coordinates."""
    width, height = paper
    runs = [(*rect, text[a:b]) for a, b, rect in regions]
    grid = _scan_grid(image)
    table = _word_grid(grid, runs, paper) if grid else None
    blocks = []
    if table:
        runs, block = table
        blocks.append(block)
    lines = []
    for run in sorted(runs, key=lambda r: (r[1]+r[3], r[0])):
        if not lines or (run[1]+run[3])/2 > lines[-1][0][3]:
            lines.append([])
        lines[-1].append(run)
    for line in lines:
        line.sort()
        top = min(r[1] for r in line)
        bottom = max(r[3] for r in line)
        tabs = "".join(f'<w:tab w:val="left" w:pos="{round(r[0]*width)}"/>' for r in line[1:])
        indent = round(line[0][0] * width)
        size = max(80, round((bottom - top) * height * 1.12))
        body = '<w:r><w:tab/></w:r>'.join(
            _word_run(v, (b-t)*height, (r-l)*width) for l,t,r,b,v in line)
        xml = (f'<w:p><w:pPr><w:tabs>{tabs}</w:tabs><w:spacing w:before="0" w:after="0" '
               f'w:line="{size}" w:lineRule="exact"/><w:ind w:left="{indent}"/></w:pPr>{body}</w:p>')
        blocks.append((top, top + size / height, xml))
    out = []
    cursor = 0
    for top, bottom, xml in sorted(blocks):
        gap = round((top - cursor) * height)
        if gap > 0:
            out.append(f'<w:p><w:pPr><w:spacing w:before="0" w:after="0" w:line="{gap}" '
                       'w:lineRule="exact"/></w:pPr></w:p>')
        out.append(xml)
        cursor = max(cursor, top) + bottom - top
    return "".join(out)


def export_docx(doc, pages, destination, rotation=0, *, mode="text", recognize=None):
    """Modes: editable text, page artwork, both, or OCR-based editable layout."""
    if mode not in ("text", "layout", "both", "reflow"):
        raise ValueError("未知 Word 导出方式")
    if not raw.FPDF_GetDocPermissions(doc) & 0x10:
        raise PermissionError("该文档未允许复制内容")
    if mode == "reflow" and recognize is None:
        raise ValueError("原页可编辑模式需要本机 GPU 识别")
    rels = "http://schemas.openxmlformats.org/package/2006/relationships"
    office = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
    drawing = "http://schemas.openxmlformats.org/drawingml/2006"
    relationships = []
    body = []
    section = _word_section()

    def start_section(paper=None):
        nonlocal section
        if body:
            body.append('<w:p><w:pPr><w:spacing w:before="0" w:after="0" w:line="1" '
                        f'w:lineRule="exact"/>{section}</w:pPr></w:p>')
        section = _word_section(paper)

    with new_file(destination) as stream, ZipFile(stream, "w", ZIP_DEFLATED) as package:
        package.writestr("[Content_Types].xml", """
        <Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
          <Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
          <Default Extension="xml" ContentType="application/xml"/>
          <Default Extension="png" ContentType="image/png"/>
          <Override PartName="/docProps/app.xml"
            ContentType="application/vnd.openxmlformats-officedocument.extended-properties+xml"/>
          <Override PartName="/word/document.xml"
            ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>
        </Types>""")
        package.writestr("_rels/.rels", f'<Relationships xmlns="{rels}"><Relationship Id="rId1" '
                         f'Type="{office}/officeDocument" Target="word/document.xml"/>'
                         f'<Relationship Id="rId2" Type="{office}/extended-properties" '
                         'Target="docProps/app.xml"/></Relationships>')
        package.writestr("docProps/app.xml",
                         '<Properties xmlns="http://schemas.openxmlformats.org/officeDocument/2006/extended-properties">'
                         f'<Application>{PRODUCT}</Application></Properties>')
        for number, index in enumerate(pages, 1):
            text, image, regions = ("", None, ()) if mode == "layout" else _read_content(
                doc, index, rotation, recognize, scan_all=mode == "reflow")
            if mode == "reflow" and regions:
                paper = _paper_size(doc, index, rotation)
                start_section(paper)
                body.append(_editable_scan(image, paper, text, regions))
                continue
            scanned = image is not None
            before = "<w:pageBreakBefore/>" if number > 1 else ""
            if mode != "text" or not text.strip():
                if image is None:
                    image = render_page(doc, index, 2 if mode == "text" else 3, rotation, preview=True)
                paper = None
                if mode != "text":
                    paper = _paper_size(doc, index, rotation)
                    start_section(paper)
                    before = ""
                picture = _docx_picture(package, relationships, image, number, paper)
                body.append(f'<w:p><w:pPr>{before}<w:spacing w:before="0" w:after="0"/>'
                            '<w:jc w:val="center"/></w:pPr>'
                            f'<w:r><w:rPr><w:sz w:val="2"/></w:rPr>{picture}</w:r></w:p>')
                before = "<w:pageBreakBefore/>"
            if text.strip():
                if mode in ("both", "reflow"):
                    start_section()
                    before = ""
                try:
                    table = "" if scanned else _word_table(doc, index, text)
                except (pdfium.PdfiumError, ValueError):
                    table = ""
                if mode == "both" or table:
                    label = f"第 {index + 1} 页  ·  可编辑内容" if mode == "both" else ""
                    if scanned:
                        label += "（扫描识别，请校对）"
                    body.append(f'<w:p><w:pPr>{before}</w:pPr><w:r><w:t>{label}</w:t></w:r></w:p>')
                    before = ""
                if table:
                    body.append(table)
                    continue
                for line in text.strip("\r\n").splitlines():
                    value = escape(line, quote=False).replace(
                        "\t", '</w:t><w:tab/><w:t xml:space="preserve">')
                    body.append(f'<w:p><w:pPr>{before}<w:spacing w:after="0"/></w:pPr>'
                                f'<w:r><w:t xml:space="preserve">{value}</w:t></w:r></w:p>')
                    before = ""
        if not body:
            raise ValueError("请选择至少一页")
        package.writestr("word/_rels/document.xml.rels",
                         f'<Relationships xmlns="{rels}">{"".join(relationships)}</Relationships>')
        package.writestr("word/document.xml", f"""
        <w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"
            xmlns:r="{office}" xmlns:wp="{drawing}/wordprocessingDrawing"
            xmlns:a="{drawing}/main" xmlns:pic="{drawing}/picture">
          <w:body>{"".join(body)}{section}</w:body></w:document>""")
    return len(relationships)


def print_pages(doc, printer, pages, rotation=0):
    if printer.outputFileName():
        _checked_output(printer.outputFileName())
    printer.setCreator(PRODUCT)
    painter = QPainter()
    if not painter.begin(printer):
        raise OSError("未能启动打印机")
    try:
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        for i, page in enumerate(pages):
            if i and not printer.newPage():
                raise OSError("无法打印下一页")
            image = render_page(doc, page, min(printer.resolution(), 240) / 72,
                                rotation, preview=True)
            target = painter.viewport()
            size = image.size().scaled(target.size(), Qt.AspectRatioMode.KeepAspectRatio)
            center = target.center()
            target.setSize(size)
            target.moveCenter(center)
            painter.drawImage(target, image)
    finally:
        painter.end()


def guarded(func):
    @wraps(func)
    def checked(self, *args, **kwargs):
        try:
            return func(self, *args, **kwargs)
        except InterruptedError as exc:
            self.statusBar().showMessage(str(exc), 5000)
        except Exception as exc:
            QMessageBox.warning(self, "PDF 阅读", str(exc) or "操作失败，请检查文件")
    return checked


class PageView(QGraphicsView):
    def __init__(self, reader):
        super().__init__(reader)
        self.reader = reader
        self.setScene(QGraphicsScene(self))
        self.setBackgroundBrush(QColor("#eeeeee" if reader.classic else "#15191f"))
        self.setFrameShape(QGraphicsView.Shape.NoFrame)
        self.setDragMode(self.DragMode.ScrollHandDrag)
        self.setTransformationAnchor(self.ViewportAnchor.AnchorUnderMouse)
        self.setResizeAnchor(self.ViewportAnchor.AnchorViewCenter)
        self.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOn)
        self.start = None
        if reader.classic:
            from widgets import icon
            self.return_top = QToolButton(self.viewport())
            self.return_top.setToolTip("返回文档顶部（Ctrl+Home）")
            self.return_top.setAccessibleName("返回文档顶部")
            self.return_top.setFixedSize(40, 40)
            arrow = icon("right", "#ffffff").pixmap(24, 24)
            self.return_top.setIcon(QIcon(arrow.transformed(QTransform().rotate(-90))))
            self.return_top.setIconSize(QSize(24, 24))
            self.return_top.setStyleSheet(
                "QToolButton {border:0; border-radius:20px; background:rgba(70,70,70,110);}"
                "QToolButton:hover {background:rgba(60,83,107,205);}")
            self.return_top.hide()
            self.return_top.clicked.connect(lambda: self.reader.go(0))
            self.verticalScrollBar().valueChanged.connect(self.sync_top)

    def sync_top(self):
        if not hasattr(self, "return_top"):
            return
        view = self.viewport()
        self.return_top.move(max(0, view.width() - 64), max(0, view.height() - 124))
        bar = self.verticalScrollBar()
        self.return_top.setVisible(self.reader.current > 0 or bar.value() > bar.minimum() + 12)

    def drawForeground(self, painter, rect):
        super().drawForeground(painter, rect)
        if self.reader.background == "夜间":
            # The night filter covers only the reading surface, including its
            # margins and notes. Exports, thumbnails and print stay unfiltered.
            painter.fillRect(rect, QColor(0, 0, 0, 105))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.sync_top()
        if hasattr(self.reader, "resize_timer"):
            self.reader.resize_timer.start()

    def wheelEvent(self, event):
        delta = event.angleDelta().y()
        if delta and event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            self.reader.zoom(1.15 if delta > 0 else 1 / 1.15)
            event.accept()
            return
        bar = self.verticalScrollBar()
        if not self.reader.continuous and (
            (delta < 0 and bar.value() == bar.maximum()) or
            (delta > 0 and bar.value() == bar.minimum())
        ):
            self.reader.step(1 if delta < 0 else -1)
            if delta > 0:
                bar.setValue(bar.maximum())
            event.accept()
            return
        super().wheelEvent(event)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self.reader.select_mode.currentIndex():
            self.start = self.mapToScene(event.pos())
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):
        super().mouseReleaseEvent(event)
        if self.start is not None:
            rect = QRectF(self.start, self.mapToScene(event.pos())).normalized()
            self.start = None
            if rect.width() > 1 and rect.height() > 1:
                self.reader.copy_area(rect)


class PdfWindow(QMainWindow):
    """A non-modal reader. The caller can present loading errors in its own UI."""

    def __init__(self, path: str, parent=None, source_ofd=None):
        super().__init__(parent, Qt.WindowType.Window)
        self.classic = getattr(parent, "classic", getattr(parent, "config", {}).get("classic", False))
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        # The PDF is the rendering input. Only the source document is persistent.
        self.linked = Path(path).is_symlink()
        self.path = Path(path).resolve()
        self.source_ofd = Path(source_ofd).resolve() if source_ofd else None
        self.source_path = self.source_ofd or self.path
        self.preview_dir = self.path.parent if self.source_ofd else None
        self.host = None
        self.temp_ofd = None
        try:
            self.source_stamp = pdfsave.stamp(self.path)
            self.doc = self._open()
            self._init_reader()
        except Exception:
            if hasattr(self, "doc"):
                self.doc.close()
            self.deleteLater()
            raise

    def _open(self):
        try:
            return pdfium.PdfDocument(self.path)
        except pdfium.PdfiumError as exc:
            if exc.err_code != raw.FPDF_ERR_PASSWORD:
                if self.path.suffix.lower() == ".ai":
                    raise ValueError("仅支持含 PDF 兼容内容的 AI 文件。请检查文件，或从原设计软件另存为兼容 PDF 的 AI。") from exc
                raise ValueError(f"无法打开 PDF，请确认文件完整。\n{exc}") from exc
        password, ok = QInputDialog.getText(
            self.parentWidget(), "打开 PDF", "输入文档密码", QLineEdit.EchoMode.Password)
        if not ok:
            raise ValueError("已取消打开 PDF")
        try:
            return pdfium.PdfDocument(self.path, password=password)
        except pdfium.PdfiumError as exc:
            raise ValueError("密码错误或文档无法打开") from exc

    def _book_key(self):
        identity = "OFD" if self.source_ofd else self.doc.get_identifier()
        data = f"{self.source_path}:{self.source_path.stat().st_size}:{identity}"
        return "books/" + hashlib.sha256(data.encode("utf8")).hexdigest()

    def _init_reader(self):
        self.count = len(self.doc)
        if not self.count:
            raise ValueError("这份 PDF 没有可阅读的页面")
        self.sizes = [self.doc.get_page_size(i) for i in range(self.count)]
        if any(not (0 < n < 1e7) for size in self.sizes for n in size):
            raise ValueError("PDF 包含无效的页面尺寸")
        access = raw.FPDF_GetDocPermissions(self.doc)
        self.can_copy = bool(access & 0x10)
        self.read_pages = {}
        self.read_regions = {}
        self.scan_panel = None
        self.can_print = bool(access & 0x4)
        self.can_assemble = bool(access & 0x400)
        self.can_annotate = bool(access & 0x20)
        self.settings = QSettings()
        self.settings.beginGroup("pdf")
        self.key = self._book_key()
        marks = json.loads(self.settings.value(self.key + "/bookmarks", "{}", type=str))
        self.bookmarks = {int(i): name for i, name in marks.items() if i.isdigit() and int(i) < self.count}
        self.notes = json.loads(self.settings.value(self.key + "/notes", "[]", type=str))
        self.note_items = []
        self.embedded, self.changes = {}, {}
        self.note_warning = ""
        if not self.source_ofd:
            try:
                self.embedded, self.note_warning = pdfnotes.read_embedded(self.path)
                stored = json.loads(self.settings.value(self.key + "/changes", "{}", type=str))
                self.changes = {key: value for key, value in stored.items() if key in self.embedded
                                and (isinstance(value, str) or value is None)} if self.can_annotate else {}
                if None in self.changes.values():
                    self._reload_notes(self.changes)
            except Exception as exc:
                self.changes = {}
                self.note_warning = f"部分原有批注不可编辑。{exc}"
        self.pending_annotations = False
        self.current = max(0, min(self.count - 1, self.settings.value(self.key + "/page", 0, type=int)))
        self.rotation = 0
        self.actual_scale = POINT_TO_DIP if self.classic else 1.0
        self.scale = self.actual_scale
        self.fit = self.settings.value("fit", "page", type=str)
        if self.fit not in ("page", "width"):
            self.fit = None
        self.selection = ""
        self.rects = {}
        self.visible = {}
        self.markers = []
        self.thumb_pages = set()
        self.found = None
        title = {".ofd": "OFD 预览", ".ai": "AI 文件的 PDF 兼容预览"}.get(self.source_path.suffix.lower(), "PDF 阅读")
        self.setWindowTitle(f"{self.source_path.name}  ·  {title}")
        self.resize(1160, 810)
        self.setMinimumSize(620, 400)
        self.setStyleSheet(READER_STYLE if self.classic else """
        QToolBar#pdfBar { border: 0; padding: 7px; spacing: 4px; background: #1e242c; }
        QToolBar#pdfBar QToolButton { color: #dce5ed; padding: 7px 9px; border-radius: 5px; }
        QToolBar#pdfBar QToolButton:checked { color: #61d1b2; background: #29423e; }
        QToolBar#pdfBar QToolButton:hover { background: #35424d; }
        QToolBar#pdfBar QToolButton:disabled { color: #73808c; }
        QTabWidget::pane { border: 0; }
        QListWidget { border: 0; background: #1d232b; color: #dce5ed; outline: 0; }
        QListWidget::item { padding: 7px; border-radius: 5px; }
        QListWidget::item:selected { background: #29423e; color: #61d1b2; }
        QSplitter::handle { background: #11161c; }
        """)
        self.background = self.settings.value("background", "默认", type=str)
        if self.background not in TONE_LABELS:
            self.background = "默认"
        self.view = PageView(self)
        self.side = QTabWidget()
        self.side.setObjectName("pdfSide")
        self.side.setMinimumWidth(238)
        self.side.setUsesScrollButtons(False)
        self.side.setStyleSheet("QTabBar::tab {min-width:0; padding:6px 7px;}")
        self.side.setMaximumWidth(440)
        self.thumbs = QListWidget()
        self.thumbs.setIconSize(QSize(222, 174) if self.classic else QSize(95, 118))
        if self.classic:
            self.thumbs.setViewMode(QListWidget.ViewMode.IconMode)
            self.thumbs.setFlow(QListWidget.Flow.TopToBottom)
            self.thumbs.setMovement(QListWidget.Movement.Static)
            self.thumbs.setWrapping(False)
            self.thumbs.setResizeMode(QListWidget.ResizeMode.Adjust)
        self.thumbs.setUniformItemSizes(True)
        self.thumbs.setSpacing(3)
        self.thumbs.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.thumbs.customContextMenuRequested.connect(self._thumb_menu)
        for page in range(self.count):
            item = QListWidgetItem(str(page + 1), self.thumbs)
            item.setSizeHint(QSize(236, 206) if self.classic else QSize(140, 135))
        self.thumbs.currentRowChanged.connect(self.go)
        self.thumbs.verticalScrollBar().valueChanged.connect(self._queue)
        self.outline = QListWidget()
        self.marks = QListWidget()
        self.annotations = QListWidget()
        self.annotations.setWordWrap(True)
        self.side.addTab(self._preview_panel() if self.classic else self.thumbs, "预览")
        self.side.addTab(self.outline, "目录")
        self.outline.currentItemChanged.connect(self._jump_link)
        self.marks.currentItemChanged.connect(self._jump_link)
        self.mark_panel = QWidget()
        mark_layout = QVBoxLayout(self.mark_panel)
        mark_layout.setContentsMargins(5, 6, 5, 6)
        buttons = QHBoxLayout()
        self.add_mark = QToolButton()
        self.add_mark.setText("添加")
        self.add_mark.setToolTip("添加当前页书签")
        self.add_mark.clicked.connect(lambda: None if self.current in self.bookmarks else self.toggle_mark())
        self.remove_mark = QToolButton()
        self.remove_mark.setText("删除")
        self.remove_mark.clicked.connect(lambda: self._edit_item(self.marks, True))
        self.clear_marks = QToolButton()
        self.clear_marks.setText("清空")
        self.clear_marks.clicked.connect(self._clear_marks)
        for action in (self.add_mark, self.remove_mark, self.clear_marks):
            buttons.addWidget(action)
        buttons.addStretch()
        mark_layout.addLayout(buttons)
        mark_layout.addWidget(self.marks)
        self.marks.currentItemChanged.connect(
            lambda item, _: self.remove_mark.setEnabled(bool(item and item.data(Qt.ItemDataRole.UserRole) is not None)))
        self.side.addTab(self.mark_panel, "书签")
        self.annotation_panel = QWidget()
        layout = QVBoxLayout(self.annotation_panel)
        layout.setContentsMargins(5, 6, 5, 6)
        self.note_filter = QComboBox()
        self.note_filter.addItems(["全部内容", "高亮", "下划线", "笔记", "原有批注", "本地新增"])
        self.note_filter.currentIndexChanged.connect(lambda: self._refresh_notes())
        layout.addWidget(self.note_filter)
        self.annotations.currentItemChanged.connect(self._jump_link)
        layout.addWidget(self.annotations, 1)
        save_notes = QToolButton()
        save_notes.setText("导出筛选结果（JSON）")
        save_notes.setEnabled(self.can_copy)
        save_notes.clicked.connect(self.export_notes)
        layout.addWidget(save_notes)
        if self.note_warning:
            warning = QLabel(self.note_warning)
            warning.setWordWrap(True)
            warning.setTextFormat(Qt.TextFormat.PlainText)
            layout.addWidget(warning)
        self.side.addTab(self.annotation_panel, "批注")
        for listing in (self.marks, self.annotations):
            listing.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
            listing.customContextMenuRequested.connect(lambda pos, w=listing: self._edit_menu(w, pos))
            listing.itemDoubleClicked.connect(lambda _, w=listing: self._edit_item(w))
        self.side.currentChanged.connect(self._queue)
        for entry in self.doc.get_toc():
            dest = entry.get_dest()
            if dest:
                self._link(self.outline, "  " * entry.level + entry.get_title(), dest.get_index())
        if not self.outline.count():
            self._link(self.outline, "此文档没有内嵌目录", None)
        splitter = QSplitter()
        splitter.setObjectName("pdfSplit")
        splitter.addWidget(self.side)
        splitter.addWidget(self.view)
        splitter.setStretchFactor(1, 1)
        splitter.setSizes([260 if self.classic else 215, 920])
        splitter.setChildrenCollapsible(False)
        self.setCentralWidget(self._navigation(splitter) if self.classic else splitter)
        self._controls()
        self._refresh_marks()
        self._refresh_notes()
        self.render_timer = QTimer(self, interval=16, singleShot=True)
        self.render_timer.timeout.connect(self._render_visible)
        self.resize_timer = QTimer(self, interval=85, singleShot=True)
        self.resize_timer.timeout.connect(self._resize_view)
        self.view.verticalScrollBar().valueChanged.connect(self._queue)
        self.view.horizontalScrollBar().valueChanged.connect(self._queue)
        self.view.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.view.customContextMenuRequested.connect(self._canvas_menu)
        self._layout()

    def _preview_panel(self):
        panel = QWidget()
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(3, 3, 3, 0)
        toolbar = QHBoxLayout()
        self.thumb_plus, self.thumb_minus = QToolButton(), QToolButton()
        for button, label, step in ((self.thumb_plus, "＋ 放大", 24), (self.thumb_minus, "− 缩小", -24)):
            button.setText(label)
            button.clicked.connect(lambda _, change=step: self._thumb_zoom(change))
            toolbar.addWidget(button)
        toolbar.addStretch()
        close = QToolButton()
        close.setText("×")
        close.setToolTip("收起预览")
        close.clicked.connect(lambda: self.side_action.trigger())
        toolbar.addWidget(close)
        layout.addLayout(toolbar)
        layout.addWidget(self.thumbs)
        return panel

    def _navigation(self, splitter):
        from widgets import icon
        area = QWidget()
        layout = QHBoxLayout(area)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        rail = QWidget()
        rail.setObjectName("pdfRail")
        buttons = QVBoxLayout(rail)
        buttons.setContentsMargins(0, 6, 0, 0)
        self.side_buttons = {}
        for i in range(self.side.count()):
            self.side.widget(i).setObjectName("pdfPanel")
        self.side.setAutoFillBackground(True)
        self.side.tabBar().hide()
        self.side.hide()
        for label, symbol, index in (("目录", "files", 1), ("书签", "star", 2),
                                      ("预览", "grid", 0), ("注释", "edit", 3)):
            button = self.side_buttons[label] = QToolButton()
            button.setText(label)
            button.setIcon(icon(symbol, "#414d57"))
            button.setIconSize(QSize(19, 19))
            button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextUnderIcon)
            button.setFixedSize(44, 56)
            button.setCheckable(True)
            button.setProperty("page", index)
            button.clicked.connect(lambda _, i=index: self._choose_side(i))
            buttons.addWidget(button)
        buttons.addStretch()
        self.side.currentChanged.connect(self._sync_side)
        layout.addWidget(rail)
        layout.addWidget(splitter, 1)
        return area

    def _choose_side(self, index):
        self.side_action.setChecked(self.side.isHidden() or self.side.currentIndex() != index)
        self.side.setCurrentIndex(index)
        self._toggle_side()

    def _sync_side(self):
        for button in self.side_buttons.values():
            button.setChecked(not self.side.isHidden() and button.property("page") == self.side.currentIndex())

    @staticmethod
    def _link(listing, label, page):
        item = QListWidgetItem(label, listing)
        item.setData(Qt.ItemDataRole.UserRole, page)
        item.setToolTip(label)
        if page is None:
            item.setFlags(Qt.ItemFlag.NoItemFlags)

    def _jump_link(self, item, _):
        if item is not None:
            page = item.data(Qt.ItemDataRole.UserRole)
            if page is not None:
                self.go(page)

    def _refresh_marks(self):
        self.marks.clear()
        for i in sorted(self.bookmarks):
            self._link(self.marks, f"★    {self.bookmarks[i]}", i)
        if not self.bookmarks:
            self._link(self.marks, "按 Ctrl+B 收藏当前页", None)
        self.mark_action.setChecked(self.current in self.bookmarks)
        self.add_mark.setEnabled(self.current not in self.bookmarks)
        self.clear_marks.setEnabled(bool(self.bookmarks))
        self.remove_mark.setEnabled(False)

    def toggle_mark(self):
        if self.current in self.bookmarks:
            del self.bookmarks[self.current]
        elif len(self.bookmarks) >= 200:
            self.mark_action.setChecked(False)
            self.statusBar().showMessage("最多保留 200 个书签，请先移除其他书签", 4000)
            return
        else:
            self.bookmarks[self.current] = f"第 {self.current + 1} 页"
        self._store_marks()
        self.statusBar().showMessage("已收藏当前页，双击书签可改名" if self.current in self.bookmarks else "已移除书签", 2500)

    def _store_marks(self):
        self.settings.setValue(self.key + "/bookmarks", json.dumps(self.bookmarks, ensure_ascii=False))
        self._refresh_marks()

    def _clear_marks(self):
        if QMessageBox.question(self, "清空书签", "确认清空这份文件的本地书签？") == QMessageBox.StandardButton.Yes:
            self.bookmarks.clear()
            self._store_marks()

    def _edit_menu(self, listing, pos):
        item = listing.itemAt(pos)
        if item is None or item.data(Qt.ItemDataRole.UserRole) is None:
            return
        listing.setCurrentItem(item)
        menu = QMenu(self)
        if listing is self.marks:
            menu.addAction("重命名", lambda: self._edit_item(listing))
            menu.addAction("删除", lambda: self._edit_item(listing, True))
            menu.addAction("清空书签", self._clear_marks)
        else:
            self._note_actions(menu)
        menu.exec(listing.viewport().mapToGlobal(pos))
        menu.deleteLater()

    @guarded
    def _edit_item(self, listing, delete=False):
        row = listing.currentRow()
        item = listing.currentItem()
        if item is None or item.data(Qt.ItemDataRole.UserRole) is None:
            return
        index = item.data(Qt.ItemDataRole.UserRole)
        if listing is self.marks:
            if delete:
                del self.bookmarks[index]
            else:
                name, ok = QInputDialog.getText(self, "重命名书签", "名称", text=self.bookmarks[index])
                if not ok or not name.strip():
                    return
                self.bookmarks[index] = name.strip()
            self._store_marks()
        else:
            ident, note = self.rows[row]
            if not self.can_annotate:
                return
            text = None
            if not delete:
                text, ok = QInputDialog.getMultiLineText(self, "编辑批注", "内容", note[3])
                if not ok:
                    return
                text = text.strip()
            if isinstance(ident, str):
                changes = {**self.changes, ident: text}
                if delete:
                    self._reload_notes(changes)
                self.changes = changes
            elif delete:
                del self.notes[ident]
            else:
                self.notes[ident][3] = text
            self._refresh_notes(save=True)

    def _reload_notes(self, changes):
        replacement = (pdfium.PdfDocument(pdfnotes.preview_bytes(self.path, changes))
                       if None in changes.values() else pdfium.PdfDocument(self.path))
        if len(replacement) != self.count:
            replacement.close()
            raise ValueError("文档页数已变化，请重新打开。")
        self.doc.close()
        self.doc = replacement
        if hasattr(self, "render_timer"):
            self.clear_read_pages()
            self._invalidate()
            for i in self.thumb_pages:
                self.thumbs.item(i).setIcon(QIcon())
            self.thumb_pages.clear()

    @guarded
    def reset_edits(self):
        if not self.changes:
            return
        if QMessageBox.question(self, "还原原有批注", "放弃对原有批注的本地修改和删除？新增批注会保留。") == QMessageBox.StandardButton.Yes:
            if None in self.changes.values():
                self._reload_notes({})
            self.changes = {}
            self._refresh_notes(save=True)

    def _note_actions(self, menu):
        row = self.annotations.currentRow()
        if 0 <= row < len(self.rows):
            text = self.rows[row][1][3]
            menu.addAction("复制批注", lambda: self._copy(text)).setEnabled(bool(text) and self.can_copy)
            menu.addAction("编辑批注", lambda: self._edit_item(self.annotations)).setEnabled(self.can_annotate)
            menu.addAction("删除批注", lambda: self._edit_item(self.annotations, True)).setEnabled(self.can_annotate)

    def _note_menu(self, menu, pos):
        for item in self.view.items(pos):
            key = item.data(1)
            if key is None:
                continue
            if not any(k == key for k, _ in self.rows):
                self.note_filter.setCurrentIndex(0)
            for row, (ident, _) in enumerate(self.rows):
                if key == ident:
                    self.annotations.blockSignals(True)
                    self.annotations.setCurrentRow(row)
                    self.annotations.blockSignals(False)
                    self._note_actions(menu)
                    menu.addSeparator()
                    return

    def _all_notes(self):
        for key, source in self.embedded.items():
            text = self.changes.get(key, source[3])
            if text is not None:
                yield key, [*source[:3], text]
        yield from enumerate(self.notes)

    @guarded
    def export_notes(self):
        if not self.rows or not self.can_copy:
            self.statusBar().showMessage("没有可导出的批注", 3000)
            return
        path = self._target("批注", "json")
        if path:
            data = [{"page": page + 1, "kind": kind, "rect_pt": rect, "text": text,
                     "origin": "原有" if isinstance(key, str) else "本地"}
                    for key, (page, kind, rect, text) in self.rows]
            with new_file(path) as out:
                out.write(json.dumps(data, ensure_ascii=False, indent=2).encode("utf8"))
            self.statusBar().showMessage(f"已导出 {len(data)} 条批注至 {path}", 6000)

    def _refresh_notes(self, save=False):
        self.annotations.clear()
        self.rows = []
        selected = self.note_filter.currentText()
        for key, note in self._all_notes():
            i, kind, _, text = note
            origin = "原有批注" if isinstance(key, str) else "本地新增"
            if selected in ("全部内容", origin, kind):
                self.rows.append((key, note))
                self._link(self.annotations, f"第 {i + 1} 页  ·  {kind}  ·  {origin}\n{text or '双击添加笔记'}", i)
        if not self.rows:
            self._link(self.annotations, f"此文档没有{selected}" if self.note_filter.currentIndex()
                       else "选高亮、下划线或笔记后拖出选区", None)
        if save:
            self.pending_annotations = bool(self.notes or self.changes)
            self.settings.setValue(self.key + "/notes", json.dumps(self.notes, ensure_ascii=False))
            self.settings.setValue(self.key + "/changes", json.dumps(self.changes, ensure_ascii=False))
            self._draw_notes()
            self.statusBar().showMessage("批注已保存在本机，按 Ctrl+S 另存为带批注的 PDF", 6000)
            if self.host:
                self.host.update_label(self)

    def _draw_notes(self):
        scene = self.view.scene()
        for item in self.note_items:
            scene.removeItem(item)
        self.note_items.clear()
        for key, (i, kind, (l, b, r, t), text) in self._all_notes():
            if i not in self.rects:
                continue
            with closing(self.doc[i]) as page:
                conv = self._converter(page, i)
                offset = self.rects[i].topLeft()
                start = QPointF(*conv.to_bitmap(l, b)) / 10 + offset
                end = QPointF(*conv.to_bitmap(r, b)) / 10 + offset
                opposite = QPointF(*conv.to_bitmap(r, t)) / 10 + offset
            if isinstance(key, str):
                # PDFium draws original marks. An invisible hit target provides
                # context editing without painting over their actual appearance.
                item = scene.addRect(QRectF(start, opposite).normalized(),
                                     QPen(Qt.PenStyle.NoPen), QColor(0, 0, 0, 0))
            elif kind == "下划线":
                item = scene.addLine(start.x(), start.y(), end.x(), end.y(), QPen(QColor("#168363"), 1.5))
            else:
                rect = QRectF(start, opposite).normalized()
                color = QColor(255, 205, 31, 110)
                if kind == "笔记":
                    rect = QRectF(rect.topLeft(), QPointF(18, 18) + rect.topLeft())
                    color = QColor("#ffb943")
                item = scene.addRect(rect, QPen(Qt.PenStyle.NoPen), color)
            item.setToolTip(escape(text or kind))
            item.setData(1, key)
            item.setZValue(3)
            self.note_items.append(item)

    def _action(self, menu, label, callback, keys=None, *, checkable=False, enabled=True):
        action = QAction(label, self)
        action.setCheckable(checkable)
        action.setEnabled(enabled)
        if keys:
            action.setShortcuts(keys if isinstance(keys, list) else [keys])
            action.setToolTip(f"{label}  ·  {action.shortcut().toString()}")
        action.triggered.connect(lambda _=False: callback())
        self.addAction(action)
        if menu:
            menu.addAction(action)
        return action

    def _controls(self):
        bar = QToolBar("阅读")
        bar.setObjectName("pdfBar")
        bar.setMovable(False)
        self.addToolBar(bar)
        more = self.more = QMenu(self)
        self.side_action = self._action(more if self.classic else bar, "侧栏", self._toggle_side, "F4",
                                        checkable=True)
        self.side_action.setChecked(not self.classic)
        button = QToolButton()
        button.setText("工具" if self.classic else "工具 ")
        button.setProperty("popup", True)
        button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        button.setMenu(more)
        if not self.classic:
            bar.addWidget(button)
        previous = self._action(bar, "上一页", lambda: self.step(-1), ["PgUp", "Left"])
        self.page_number = QSpinBox()
        self.page_number.setRange(1, self.count)
        self.page_number.setKeyboardTracking(False)
        self.page_number.setToolTip("跳转到指定页")
        self.page_number.valueChanged.connect(lambda n: self.go(n - 1))
        bar.addWidget(self.page_number)
        bar.addWidget(QLabel(f" / {self.count}  "))
        following = self._action(bar, "下一页", lambda: self.step(1), ["PgDown", "Right"])
        bar.addSeparator()
        self.zoom_out = self._action(bar, "−", lambda: self._zoom_step(-1), "Ctrl+-")
        self.level = QComboBox()
        if self.classic:
            self.level.addItems(list(ZOOM_LABELS.values()) + [f"{n}%" for n in ZOOM_STEPS])
            self.level.setEditable(True)
            self.level.lineEdit().setReadOnly(True)
            self.level.lineEdit().setAlignment(Qt.AlignmentFlag.AlignCenter)
            self.level.setMaxVisibleItems(self.level.count())
        else:
            self.level.addItems(["适合页面", "适合宽度", "25%", "50%", "75%", "85%", "100%",
                                 "115%", "125%", "150%", "200%", "300%", "400%"])
        self.zoom_count = self.level.count()
        self.level.activated.connect(self._set_zoom)
        bar.addWidget(self.level)
        self.zoom_in = self._action(bar, "＋", lambda: self._zoom_step(1), ["Ctrl++", "Ctrl+="])
        self.mode = QComboBox(self)
        self.mode.addItems(["单页", "连续", "双页", "双页连续"])
        self.mode.setCurrentIndex(1)
        self.mode.currentIndexChanged.connect(self._layout)
        if self.classic:
            from widgets import icon
            self.mode.hide()
            bar.addSeparator()
            reverse = self._action(more, "逆时针旋转", lambda: self.rotate(-90), ["Ctrl+Shift+R", "Ctrl+Shift+-"])
            clockwise = icon("rotate", "#414d57")
            reverse.setIcon(QIcon(clockwise.pixmap(34, 34).transformed(QTransform.fromScale(-1, 1))))
            bar.addAction(reverse)
            forward = self._action(bar, "旋转", lambda: self.rotate(90), ["Ctrl+R", "Ctrl+Shift++", "Ctrl+Shift+="])
            forward.setIcon(clockwise)
            self.tone_button = QToolButton()
            self.tone_button.setText("更换背景")
            self.tone_button.setProperty("popup", True)
            self.tone_button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
            bar.addWidget(self.tone_button)
            self.single_action = self._action(bar, "单页", lambda: self._columns(1), checkable=True)
            self.double_action = self._action(bar, "双页", lambda: self._columns(2), checkable=True)
            bar.addSeparator()
            bar.addWidget(button)
        else:
            bar.addWidget(self.mode)
            self._action(bar, "旋转", lambda: self.rotate(90), ["Ctrl+R", "Ctrl+Shift++", "Ctrl+Shift+="])
        self.select_mode = QComboBox()
        self.select_mode.addItems(["拖动", "框选文字", "截取图片", "高亮", "下划线", "笔记"])
        for i in range(1, 6):
            self.select_mode.model().item(i).setEnabled(self.can_copy if i < 3 else self.can_annotate)
        self.select_mode.currentIndexChanged.connect(
            lambda i: self.view.setDragMode(QGraphicsView.DragMode.RubberBandDrag if i
                                            else QGraphicsView.DragMode.ScrollHandDrag))
        bar.addWidget(self.select_mode)
        self.mark_action = self._action(bar, "书签", self.toggle_mark, "Ctrl+B", checkable=True)
        self._action(bar, "查找", self.focus_search, "Ctrl+F")
        if self.source_ofd:
            self._action(bar, "转为 PDF", self.save_copy)
        self._action(bar, "转 Word", self.save_word, enabled=self.can_copy)
        print_button = self.print_button = QToolButton()
        print_button.setText("打印")
        print_button.setProperty("popup", True)
        print_button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.print_menu = QMenu(print_button)
        print_button.setMenu(self.print_menu)
        print_button.setEnabled(self.can_print)
        open_doc = self._action(more, "打开文档…", self.pick_document, "Ctrl+O")
        self._action(more, "新建标签", self.new_tab, "Ctrl+N")
        self._action(more, "在新窗口打开…", lambda: self.pick_document(True), "Ctrl+Shift+N")
        self._action(more, "当前标签移到新窗口", self.detach)
        save_doc = self._action(more, "另存为 PDF（含本地批注及书签）…", self.save_copy, "Ctrl+S")
        if self.classic:
            for act, label, symbol in ((open_doc, "打开", "open"), (save_doc, "另存", "save")):
                act.setIconText(label)
                act.setIcon(icon(symbol, "#414d57"))
                bar.insertAction(previous, act)
                bar.widgetForAction(act).setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
            previous.setIcon(icon("left", "#414d57"))
            following.setIcon(icon("right", "#414d57"))
            bar.setIconSize(QSize(17, 17))
            bar.insertWidget(previous, print_button)
            bar.insertSeparator(previous)
        else:
            bar.addWidget(print_button)
        self._action(more, "将批注写回原 PDF 并备份…", self.save_original,
                     enabled=self.can_annotate and self.source_path.suffix.lower() == ".pdf" and not self.linked)
        self._action(more, "还原原有批注…", self.reset_edits, enabled=self.can_annotate)
        self._action(more, "打开所在文件夹", self.open_folder)
        more.addSeparator()
        for label, long_label, callback, keys in (
                ("打印", "打印…", self.print_doc, "Ctrl+P"),
                ("发票打印", "发票打印（一页两张）…", lambda: self.batch_print(True), None),
                ("批量打印", "批量打印…", self.batch_print, None)):
            action = self._action(more, long_label, callback, keys, enabled=self.can_print)
            if self.classic:
                self.print_menu.addAction(label, action.trigger).setEnabled(self.can_print)
            else:
                self.print_menu.addAction(action)
        self._action(more, "导出为图片…", self.save_images, "Ctrl+Shift+S", enabled=self.can_copy)
        self._action(more, "导出纯文本…", self.save_text, enabled=self.can_copy)
        self._action(more, "PDF 转 Word（离线）…", self.save_word, enabled=self.can_copy)
        self.read_action = self._action(more, "识别文档文字…", self.read_document_text,
                                        "Ctrl+Shift+T", enabled=self.can_copy)
        self.scan_action = self._action(more, "整页识别图文混排…",
                                        lambda: self.read_document_text(scan_all=True), enabled=self.can_copy)
        self.results_action = self._action(more, "查看识别结果", self.show_read_pages, enabled=False)
        self._action(more, "复制本页文字", self.copy_text, "Ctrl+Shift+C", enabled=self.can_copy)
        self._action(more, "提取或重排页面…", self.extract, enabled=self.can_assemble)
        self._action(more, "按页拆分…", self.split_pdf, enabled=self.can_assemble)
        self._action(more, "追加合并 PDF…", self.merge, enabled=self.can_assemble)
        more.addSeparator()
        self._action(more, "首页", lambda: self.go(0), "Ctrl+Home")
        self._action(more, "末页", lambda: self.go(self.count - 1), "Ctrl+End")
        if not self.classic:
            self._action(more, "逆时针旋转", lambda: self.rotate(-90), ["Ctrl+Shift+R", "Ctrl+Shift+-"])
        self._action(more, "顺时针旋转", lambda: self.rotate(90))
        for idx, label in enumerate(("单页视图", "连续视图", "双页视图", "双页连续视图")):
            self._action(more, label, lambda i=idx: self.mode.setCurrentIndex(i))
        for idx, label in enumerate(("高亮", "下划线", "笔记"), 3):
            self._action(more, label, lambda i=idx: self.select_mode.setCurrentIndex(i),
                         enabled=self.can_annotate)
        defaults = more.addMenu("设置默认打开缩放比" if self.classic else "默认打开缩放比")
        for method, label in ZOOM_LABELS.items():
            self._action(defaults, label, lambda key=method: self._set_default(key))
        tones = more.addMenu("阅读背景")
        self.tones = {}
        for tone, label in TONE_LABELS.items():
            self.tones[tone] = self._action(tones, label if self.classic else tone,
                                           lambda t=tone: self.set_tone(t), checkable=True)
        if self.classic:
            self.tone_button.setMenu(tones)
        self._action(more, "切换夜间模式",
                     lambda: self.set_tone("默认" if self.background == "夜间" else "夜间"), "Ctrl+I")
        self.tones.get(self.background, self.tones["默认"]).setChecked(True)
        self.pin = self._action(more, "窗口置顶", self.toggle_top, "Ctrl+T", checkable=True)
        self.full_action = self._action(more, "全屏阅读", self._full_screen, "F11")
        self._action(more, "文档属性", self.info, "Ctrl+D")
        self._action(more, "PDF、AI 和 OFD 默认打开方式…", self.associations)
        self._action(more, "阅读帮助与关于", self.reader_help, "F1")
        self.ask_close = self._action(more, "关闭多个标签时询问",
                                      self.toggle_close_question, checkable=True)
        self.ask_close.setChecked(self.settings.value("askCloseTabs", True, type=bool))
        self._action(more, "关闭文档", self.close_document, "Ctrl+W")
        self._action(None, "取消", self.escape, "Esc")
        for method, shortcut in (("actual", "Ctrl+1"), ("page", "Ctrl+0"), ("width", "Ctrl+2")):
            self._action(more, ZOOM_LABELS[method], lambda key=method: self._zoom_preset(key), shortcut)
        self._action(None, "全选文档文字", self.select_all, "Ctrl+A", enabled=self.can_copy)
        self._action(None, "复制所选内容", self.copy_selection, "Ctrl+C", enabled=self.can_copy)
        self.search_bar = QToolBar("查找")
        self.search_bar.setObjectName("pdfBar")
        self.search_bar.setMovable(False)
        self.addToolBarBreak()
        self.addToolBar(self.search_bar)
        self.search = QLineEdit()
        self.search.setMaximumWidth(380)
        self.search.setPlaceholderText("在文档中查找，按回车继续")
        self.search.setClearButtonEnabled(True)
        self.search.returnPressed.connect(self.find)
        self.search.textChanged.connect(self._clear_found)
        self.search_bar.addWidget(self.search)
        self._action(self.search_bar, "上一个", lambda: self.find(-1), "Shift+F3")
        self._action(self.search_bar, "下一个", self.find, "F3")
        self.case = self._action(self.search_bar, "区分大小写", self._clear_found, checkable=True)
        self.search_bar.addAction(self.read_action)
        self.search_bar.addAction(self.scan_action)
        self._action(self.search_bar, "关闭查找", self.close_search)
        self.search_bar.hide()
        self.report = QLabel()
        self.statusBar().addPermanentWidget(self.report)
        self.statusBar().showMessage("按住 Ctrl 滚轮缩放    ·    F11 全屏    ·    Ctrl+F 查找")

    def _toggle_side(self):
        self.side.setVisible(self.side_action.isChecked())
        if self.classic:
            self._sync_side()
        self._queue()

    @guarded
    def pick_document(self, separate=False):
        paths, _ = QFileDialog.getOpenFileNames(self, "打开文档", str(self.source_path.parent),
                                               "文档 (*.pdf *.ofd *.ai)")
        for path in paths:
            if self.host and not separate:
                self.host.open_path(path)
            else:
                owner = self.host.parentWidget() if self.host else self.parentWidget()
                open_document(path, owner, separate=separate)

    def new_tab(self):
        if self.host:
            self.host.new_tab()
        else:
            self.pick_document()

    def toggle_close_question(self):
        enabled = self.ask_close.isChecked()
        self.settings.setValue("askCloseTabs", enabled)
        for w in QApplication.topLevelWidgets():
            if isinstance(w, PdfTabs):
                for i in range(w.tabs.count()):
                    reader = w.tabs.widget(i)
                    if isinstance(reader, PdfWindow):
                        reader.ask_close.setChecked(enabled)

    def detach(self):
        if self.host:
            self.host.detach(self.host.tabs.indexOf(self))
        else:
            self.statusBar().showMessage("当前文档已经在独立窗口中", 2500)

    def close_document(self):
        if self.host:
            self.host.close_tab(self.host.tabs.indexOf(self))
        else:
            self.close()

    def _set_default(self, key):
        self.settings.setValue("fit", key)
        self._zoom_preset(key)
        self.statusBar().showMessage(f"已将 {ZOOM_LABELS[key]} 设为默认缩放", 3500)

    def _zoom_preset(self, key):
        text = "100%" if key == "actual" and not self.classic else ZOOM_LABELS[key]
        self._set_zoom(self.level.findText(text))

    def associations(self):
        import integration
        integration.show(self)

    def reader_help(self):
        QMessageBox.information(self, "关于 PDF 阅读器",
            "千千看图  ·  本地阅读与批注\n\n"
            "Ctrl+O 打开文档，Ctrl+Tab 切换标签，Ctrl+W 关闭标签。\n"
            "右键标签可移到新窗口。F11 全屏，Ctrl+滚轮缩放。\n"
            "从拖动菜单选择框选文字或批注方式。右键批注可编辑或删除。\n"
            "Ctrl+N 新建标签。Ctrl+S 另存带批注的 PDF。\n"
            "Ctrl+Shift+T 选页识别。Ctrl+F 可查找识别结果，Ctrl+Shift+C 复制本页文字。\n"
            "默认优先读取文本层。图文混排可在查找栏点“整页识别图文混排”，"
            "用本机 GPU 重新识别整页。识别后可在原页按文字块查找和框选。\n"
            "转 Word 可选“原页可编辑”还原清晰线框表格。侧向扫描请先旋转。\n"
            "普通 PDF 可通过工具菜单单独确认写回批注并备份原件。")

    @guarded
    def select_all(self):
        if self.can_copy:
            self.selection = "\n\n".join(self._page_text(i) for i in
                                         self._progress(range(self.count), "正在选取文档文字")).strip()
            self.statusBar().showMessage(f"已选择全文 {len(self.selection)} 个字符。按 Ctrl+C 复制", 5000)

    def copy_selection(self):
        if self.can_copy:
            if self.selection:
                self._copy(self.selection)
            else:
                self.statusBar().showMessage("先框选文字，或按 Ctrl+A 选择全文。", 3000)

    def _canvas_menu(self, pos):
        menu = QMenu(self)
        self._note_menu(menu, pos)
        for label in ("复制所选内容", "复制本页文字", "识别文档文字…", "整页识别图文混排…", "全选文档文字", "实际大小", "适合页面", "适合宽度",
                      self.full_action.text(), "打印…", "批量打印…", "发票打印（一页两张）…", "打开所在文件夹"):
            for action in self.actions():
                if action.text() == label:
                    menu.addAction(action)
                    break
        menu.exec(self.view.viewport().mapToGlobal(pos))
        menu.deleteLater()

    def _thumb_menu(self, pos):
        menu = QMenu(self)
        menu.addAction("放大预览页面", lambda: self._thumb_zoom(24))
        menu.addAction("缩小预览页面", lambda: self._thumb_zoom(-24))
        menu.exec(self.thumbs.viewport().mapToGlobal(pos))
        menu.deleteLater()

    def _thumb_zoom(self, delta):
        if self.classic:
            size = min(366, max(78, self.thumbs.iconSize().width() + delta))
            height = round(size * 174 / 222)
            hint = QSize(max(230, size + 14), height + 32)
            self.thumb_minus.setEnabled(size > 78)
            self.thumb_plus.setEnabled(size < 366)
        else:
            size = min(182, max(62, self.thumbs.iconSize().width() + delta))
            height = int(size * 1.24)
            hint = QSize(size + 40, height + 18)
        self.thumbs.setIconSize(QSize(size, height))
        for i in range(self.count):
            self.thumbs.item(i).setSizeHint(hint)
        for i in self.thumb_pages:
            self.thumbs.item(i).setIcon(QIcon())
        self.thumb_pages.clear()
        self.thumbs.scrollToItem(self.thumbs.item(self.current))
        self._queue()

    def toggle_top(self):
        host = self.host or self
        host.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, self.pin.isChecked())
        host.show()

    @guarded
    def open_folder(self):
        if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.source_path.parent))):
            raise OSError("无法打开所在目录")

    @guarded
    def save_copy(self):
        path = self._target("副本")
        if not path:
            return False
        if pdfsave.stamp(self.path) != self.source_stamp:
            raise ValueError("原文件在打开后已变化。为避免将批注写入其他内容，请重新打开。")
        save_annotated(self.path, path, self.notes, self.bookmarks, self.rotation, changes=self.changes)
        self.pending_annotations = False
        if self.host:
            self.host.update_label(self)
        self.statusBar().showMessage(f"已另存为 {path}", 7000)
        return True

    @guarded
    def save_original(self):
        if not self.notes and not self.changes:
            self.statusBar().showMessage("没有需要写回的批注。", 4000)
            return False
        if self.source_ofd or self.linked or self.source_path.suffix.lower() != ".pdf":
            raise ValueError("此文档仅支持另存为 PDF。")
        pdfsave.check(self.path, self.source_stamp)
        if QMessageBox.question(self, "确认覆盖原 PDF",
                f"将批注写入 {self.source_path.name}，并在同一文件夹生成 .original.bak 备份。"
                "\n本地书签和临时旋转不会写回。要继续吗？",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
            return False
        backup, self.embedded = pdfsave.replace(self, save_annotated)
        self.clear_read_pages()
        self.source_stamp = pdfsave.stamp(self.path)
        self.settings.remove(self.key + "/notes")
        self.settings.remove(self.key + "/changes")
        self.key = self._book_key()
        self.notes, self.changes = [], {}
        self._store_marks()
        self._refresh_notes(save=True)
        self._invalidate()
        for i in self.thumb_pages:
            self.thumbs.item(i).setIcon(QIcon())
        self.thumb_pages.clear()
        self.statusBar().showMessage(f"已写回批注，备份保存在 {backup}", 10000)
        return True

    def confirm_close(self):
        if not self.pending_annotations:
            return True
        dialog = QMessageBox(self)
        dialog.setWindowTitle("保存 PDF 修改")
        dialog.setTextFormat(Qt.TextFormat.PlainText)
        dialog.setText(f"是否将批注写入 PDF？\n{self.source_path.name}")
        dialog.setInformativeText("选择“不写入”会保留本机批注，下次用千千看图打开仍能查看。")
        copy = dialog.addButton("另存为…", QMessageBox.ButtonRole.AcceptRole)
        original = dialog.addButton("覆盖原件并备份…", QMessageBox.ButtonRole.ActionRole)
        original.setVisible(not self.source_ofd and not self.linked
                            and self.source_path.suffix.lower() == ".pdf" and self.can_annotate)
        local = dialog.addButton("不写入，仅保留本机", QMessageBox.ButtonRole.DestructiveRole)
        cancel = dialog.addButton(QMessageBox.StandardButton.Cancel)
        dialog.setDefaultButton(copy)
        dialog.setEscapeButton(cancel)
        dialog.exec()
        clicked = dialog.clickedButton()
        dialog.deleteLater()
        if clicked is copy:
            return bool(self.save_copy())
        if clicked is original:
            return bool(self.save_original())
        return clicked is local

    def _full_screen(self):
        host = self.host or self
        if host.isFullScreen():
            (host.showMaximized if getattr(host, "_was_maximized", False) else host.showNormal)()
        else:
            host._was_maximized = host.isMaximized()
            host.showFullScreen()
        self.full_action.setText("退出全屏" if host.isFullScreen() else "全屏阅读")

    def escape(self):
        if self.search_bar.isVisible():
            self.close_search()
        elif self.select_mode.currentIndex():
            self.select_mode.setCurrentIndex(0)
        elif (self.host or self).isFullScreen():
            self._full_screen()

    @property
    def continuous(self):
        return self.mode.currentIndex() in (1, 3)

    @property
    def columns(self):
        return 1 if self.mode.currentIndex() < 2 else 2

    def _columns(self, count):
        self.mode.setCurrentIndex((count - 1) * 2 + int(self.continuous))
        self.single_action.setChecked(self.columns == 1)
        self.double_action.setChecked(self.columns == 2)

    def set_tone(self, tone):
        self.background = tone
        self.settings.setValue("background", tone)
        for name, action in self.tones.items():
            action.setChecked(name == tone)
        self._invalidate()
        self.view.viewport().update()

    def _layout(self):
        scene = self.view.scene()
        self.rects.clear()
        self.visible.clear()
        self.markers.clear()
        self.note_items.clear()
        scene.clear()
        start = 0 if self.continuous else self.current // self.columns * self.columns
        stop = self.count if self.continuous else min(self.count, start + self.columns)
        y = 0
        self.widest = self.tallest = 0
        for i in range(start, stop, self.columns):
            row = self.sizes[i:min(i + self.columns, stop)]
            if self.rotation % 180:
                row = [(h, w) for w, h in row]
            x = -(sum(w for w, _ in row) + 10 * (len(row) - 1)) / 2
            self.widest = max(self.widest, -2 * x)
            height = max(h for _, h in row)
            self.tallest = max(self.tallest, height)
            for j, (w, h) in enumerate(row):
                rect = self.rects[i + j] = QRectF(x, y, w, h)
                item = scene.addRect(rect, QPen(Qt.PenStyle.NoPen), QColor("#fafafa"))
                item.setData(0, i + j)
                x += w + 10
            y += height + (6 if self.classic else 14)
        area = scene.itemsBoundingRect()
        scene.setSceneRect(area if self.classic else area.adjusted(-12, -12, 12, 12))
        self._position()
        self._highlight()
        self._draw_notes()

    def _position(self):
        rect = self.rects[self.current]
        bounds = QRectF(rect)
        if self.columns == 2:
            bounds |= self.rects.get(self.current ^ 1, rect)
        viewport = self.view.viewport()
        if self.fit:
            if self.classic:
                # A continuous document has one scale, including mixed page sizes.
                scale = max(30, viewport.width()) / self.widest
                if self.fit == "page":
                    scale = min(scale, max(30, viewport.height()) / self.tallest)
            else:
                scale = (max(30, viewport.width() - 8)) / (bounds.width() + 24)
                if self.fit == "page":
                    scale = min(scale, max(30, viewport.height() - 8) / (bounds.height() + 24))
            self.scale = min(20, max(.00001, scale))
        self.view.setTransform(QTransform.fromScale(self.scale, self.scale))
        centered = bounds.width() * self.scale <= viewport.width()
        cy = bounds.top() + viewport.height() / (2 * self.scale) - (0 if self.classic else 10)
        self.view.centerOn(0 if centered else rect.center().x(), cy)
        self._report()
        self._queue()

    def _resize_view(self):
        if self.fit:
            self._position()
        else:
            self._queue()

    def _set_zoom(self, index):
        if not 0 <= index < self.level.count():
            return
        label = self.level.itemText(index)
        self.fit = {"适合页面": "page", "适合宽度": "width"}.get(label)
        if not self.fit:
            percent = 100 if label == "实际大小" else float(label.strip("%"))
            self.scale = self.actual_scale * percent / 100
        self._position()

    def _zoom_step(self, direction):
        if self.classic:
            percent = 100 * self.scale / self.actual_scale
            levels = ZOOM_STEPS if direction > 0 else reversed(ZOOM_STEPS)
            for value in levels:
                if direction * (value - percent) > .0001:
                    self.zoom(value / percent)
                    return
        self.zoom(1.25 if direction > 0 else 0.8)

    def zoom(self, factor):
        self.fit = None
        self.scale = min(10 * self.actual_scale, max(.05 * self.actual_scale, self.scale * factor))
        self.view.setTransform(QTransform.fromScale(self.scale, self.scale))
        self._report()
        self._queue()

    def rotate(self, angle):
        self.clear_read_pages()
        self.rotation = (self.rotation + angle) % 360
        for i in self.thumb_pages:
            self.thumbs.item(i).setIcon(QIcon())
        self.thumb_pages.clear()
        self._layout()

    def go(self, index):
        if 0 <= index < self.count:
            self.current = index
            if index in self.rects:
                self._position()
            else:
                self._layout()

    def step(self, direction):
        target = self.current + self.columns * direction
        if target >= self.count and self.current // self.columns == (self.count - 1) // self.columns:
            return
        self.go(max(0, min(self.count - 1, target)))

    def _report(self):
        self.view.sync_top()
        if self.current in self.read_pages:
            self._show_read_page(self.current)
        for widget, setter, value in ((self.thumbs, self.thumbs.setCurrentRow, self.current),
                                       (self.page_number, self.page_number.setValue, self.current + 1)):
            widget.blockSignals(True)
            setter(value)
            widget.blockSignals(False)
        self.mark_action.setChecked(self.current in self.bookmarks)
        self.add_mark.setEnabled(self.current not in self.bookmarks)
        if self.classic:
            self.single_action.setChecked(self.columns == 1)
            self.double_action.setChecked(self.columns == 2)
            value = self.scale * 100 / self.actual_scale
            percent = f"{value:.1f}".removesuffix(".0") + "%"
            active = ZOOM_LABELS[self.fit] if self.fit else percent
            self.level.setCurrentIndex(self.level.findText(active))
            self.level.setEditText(percent)
            self.level.setToolTip(f"{active}   {percent}" if self.fit else percent)
        else:
            percent = f"{self.scale:.0%}"
            if self.fit:
                self.level.setCurrentIndex(0 if self.fit == "page" else 1)
            else:
                if self.level.findText(percent) < 0:
                    if self.level.count() == self.zoom_count:
                        self.level.addItem(percent)
                    else:
                        self.level.setItemText(self.zoom_count, percent)
                self.level.setCurrentText(percent)
        self.report.setText(f"第 {self.current + 1} / {self.count} 页    ·    {percent}    ·    {self.rotation}°    ")

    def _queue(self, *_):
        if self.doc and hasattr(self, "render_timer") and not self.render_timer.isActive():
            self.render_timer.start()

    def _invalidate(self):
        for pix, _ in self.visible.values():
            self.view.scene().removeItem(pix)
        self.visible.clear()
        self._queue()

    def _render_visible(self):
        if not self.doc:
            return
        scene = self.view.scene()
        box = self.view.mapToScene(self.view.viewport().rect()).boundingRect()
        pages = {item.data(0) for item in scene.items(box) if item.data(0) is not None}
        if self.continuous and pages:
            # Prefer the requested page when several different-sized pages fit.
            def coverage(i):
                rect = self.rects[i]
                ratio = box.intersected(rect).height() / min(rect.height(), box.height())
                return round(ratio, 2), i == self.current, -i
            row = max(pages, key=coverage) // self.columns
            if row != self.current // self.columns or self.current not in pages:
                self.current = min(i for i in pages if i // self.columns == row)
                self._report()
        scale = self.scale * self.view.devicePixelRatioF()
        for i in list(self.visible):
            if i not in pages or self.visible[i][1] != scale:
                scene.removeItem(self.visible.pop(i)[0])
        for i in sorted(pages, key=lambda x: abs(x - self.current)):
            if i not in self.visible:
                rect = self.rects[i]
                try:
                    image = render_page(self.doc, i, scale, self.rotation, preview=True)
                    if self.background in ("护眼绿", "羊皮纸"):
                        painter = QPainter(image)
                        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Multiply)
                        painter.fillRect(image.rect(), QColor("#def1e6" if self.background == "护眼绿" else "#f6ebd2"))
                        painter.end()
                    pix = scene.addPixmap(QPixmap.fromImage(image))
                    pix.setTransform(QTransform.fromScale(
                        rect.width() / image.width(), rect.height() / image.height()))
                except Exception as exc:
                    pix = scene.addSimpleText(f"第 {i + 1} 页无法显示")
                    self.statusBar().showMessage(str(exc), 8000)
                pix.setPos(rect.topLeft())
                pix.setZValue(1)
                self.visible[i] = (pix, scale)
                self._queue()
                return
        self._thumb()

    def _thumb(self):
        if not self.thumbs.isVisible():
            return
        top = self.thumbs.indexAt(QPoint(14, 14)).row()
        top = max(0, top)
        height = max(self.thumbs.sizeHintForRow(top), 40)
        wanted = set(range(top, min(self.count, top + self.thumbs.height() // height + 3)))
        for i in self.thumb_pages - wanted:
            self.thumbs.item(i).setIcon(QIcon())
            self.thumb_pages.remove(i)
        for i in sorted(wanted - self.thumb_pages):
            try:
                width, height = self.sizes[i][::-1] if self.rotation % 180 else self.sizes[i]
                icon = self.thumbs.iconSize()
                scale = min(icon.width() / width, icon.height() / height)
                image = render_page(self.doc, i, scale * self.thumbs.devicePixelRatioF(),
                                    self.rotation, preview=True)
                image.setDevicePixelRatio(self.thumbs.devicePixelRatioF())
                pixmap = QPixmap.fromImage(image)
                thumbnail = QIcon(pixmap)
                thumbnail.addPixmap(pixmap, QIcon.Mode.Selected)
                self.thumbs.item(i).setIcon(thumbnail)
            except Exception as exc:
                self.thumbs.item(i).setToolTip(str(exc))
            self.thumb_pages.add(i)
            self._queue()
            return

    def _converter(self, page, index):
        rect = self.rects[index]
        return pdfium.PdfPosConv(page, (0, 0, round(rect.width() * 10),
                                        round(rect.height() * 10), self.rotation // 90))

    @guarded
    def read_document_text(self, *, scan_all=False):
        if not self.can_copy or not raw.FPDF_GetDocPermissions(self.doc) & 0x10:
            raise PermissionError("该文档未允许复制内容")
        prompt = ("用本机 GPU 重新识别整页，包含图片中的文字，已有文本也会重新识别。"
                  if scan_all else "优先提取文本层，无文本层的页面使用本机 GPU 识别。")
        pages = self._ask_pages("整页识别图文混排" if scan_all else "识别文档文字", current=True,
                                hint=prompt + "\n成功后替换上次结果，可用 Ctrl+F 查找。旋转或关闭时清除。\n\n")
        if not pages:
            return
        results, positions = {}, {}
        with DocumentExport(self, pages, "识别文档文字") as task:
            for index in task:
                text, raster, regions = _read_content(self.doc, index, self.rotation, task.recognize,
                                                       scan_all=scan_all)
                results[index] = (text, raster is not None)
                if regions:
                    positions[index] = regions
                del raster
            summary = task.summary().strip()
        if not any(text.strip() for text, _ in results.values()):
            raise ValueError("没有识别到文字，请检查页面方向和清晰度。"
                             + ("上次结果已保留。" if self.read_pages else ""))
        if self.read_pages:
            self.clear_read_pages()
        else:
            # A match in the native text layer cannot index the new OCR transcript.
            self._clear_found()
            self.selection = ""
        self.read_pages = results
        self.read_regions = positions
        if self.scan_panel is None:
            self._build_read_panel()
        self.results_action.setEnabled(True)
        for i, (text, scanned) in results.items():
            origin = ("扫描识别" if scanned else "文本层") if text.strip() else "无文字"
            self.read_page.addItem(f"第 {i + 1} 页 · {origin}", i)
        self.scan_panel.setWindowTitle(f"文档文字  ·  共 {len(results)} 页    {summary}")
        self.show_read_pages()
        self.go(pages[0])
        self.statusBar().showMessage("已提取所选页面文字。Ctrl+F 查找，F3 跳至下一处。", 6000)

    def _build_read_panel(self):
        self.scan_panel = QDockWidget("文档文字", self)
        self.scan_panel.setFeatures(QDockWidget.DockWidgetFeature.DockWidgetClosable)
        self.addDockWidget(Qt.DockWidgetArea.BottomDockWidgetArea, self.scan_panel)
        panel = QWidget()
        self.scan_panel.setWidget(panel)
        box = QVBoxLayout(panel)
        box.setContentsMargins(8, 2, 8, 6)
        row = QHBoxLayout()
        self.read_page = QComboBox()
        self.read_page.activated.connect(lambda n: self.go(self.read_page.itemData(n)))
        row.addWidget(self.read_page)
        self.read_text = QPlainTextEdit()
        self.read_text.setReadOnly(True)
        self.read_text.setPlaceholderText("此页没有识别到文字，请检查方向与清晰度。")
        self.read_text.setMaximumHeight(240)
        self.copy_match = QPushButton("复制选中")
        self.copy_match.setEnabled(False)
        self.copy_match.clicked.connect(lambda: self._copy(self.read_text.textCursor().selection().toPlainText()))
        self.read_text.copyAvailable.connect(self.copy_match.setEnabled)
        row.addWidget(self.copy_match)
        for label, callback in (("查找", self.focus_search),
                                ("复制本页", lambda: self._copy(self.read_text.toPlainText())),
                                ("复制全部", self.copy_read_pages),
                                ("清除结果", self.clear_read_pages)):
            button = QPushButton(label)
            button.clicked.connect(callback)
            row.addWidget(button)
        row.addStretch()
        box.addLayout(row)
        box.addWidget(self.read_text)

    def show_read_pages(self):
        if self.can_copy and self.read_pages:
            self.scan_panel.show()
            self._show_read_page(self.current if self.current in self.read_pages else self.read_page.currentData())

    def _show_read_page(self, index):
        if self.read_page.currentData() != index:
            self.read_page.setCurrentIndex(self.read_page.findData(index))
        if self.read_text.property("pageIndex") != index:
            self.read_text.setPlainText(self.read_pages[index][0])
            self.read_text.setProperty("pageIndex", index)

    def copy_read_pages(self):
        if self.can_copy:
            self._copy("\n\n".join(f"第 {i + 1} 页\n{text}" for i, (text, _) in self.read_pages.items()
                                   if text.strip()))

    def clear_read_pages(self):
        if self.read_pages:
            self._clear_found()
            self.selection = ""
            self.read_pages.clear()
            self.read_regions.clear()
            self.results_action.setEnabled(False)
            self.scan_panel.hide()
            self.read_page.clear()
            self.read_text.clear()
            self.read_text.setProperty("pageIndex", None)

    def focus_search(self):
        self.search_bar.show()
        self.search.setFocus()
        self.search.selectAll()

    def close_search(self):
        self._clear_found()
        self.search_bar.hide()
        self.view.setFocus()

    def _clear_found(self):
        self.found = None
        if self.read_pages:
            cursor = self.read_text.textCursor()
            cursor.clearSelection()
            self.read_text.setTextCursor(cursor)
        self._highlight()

    def _scan_ranges(self, index):
        sheet = self.rects[index]
        for a, b, (l, t, r, bottom) in self.read_regions.get(index, ()):
            yield a, b, QRectF(sheet.x() + l*sheet.width(), sheet.y() + t*sheet.height(),
                               (r-l)*sheet.width(), (bottom-t)*sheet.height())

    def _highlight(self):
        scene = self.view.scene()
        for marker in self.markers:
            scene.removeItem(marker)
        self.markers.clear()
        if not self.found or self.found[0] not in self.rects:
            return
        index, start, length = self.found
        if index in self.read_pages and self.read_pages[index][1]:
            for a, b, bounds in self._scan_ranges(index):
                if b > start and a < start + length:
                    mark = scene.addRect(bounds, QPen(Qt.PenStyle.NoPen), QColor(255, 183, 18, 135))
                    mark.setZValue(2)
                    self.markers.append(mark)
            return
        offset = self.rects[index].topLeft()
        with closing(self.doc[index]) as page, closing(page.get_textpage()) as tp:
            conv = self._converter(page, index)
            for j in range(tp.count_rects(start, length)):
                left, bottom, right, top = tp.get_rect(j)
                a = QPointF(*conv.to_bitmap(left, top)) / 10
                b = QPointF(*conv.to_bitmap(right, bottom)) / 10
                bounds = QRectF(a + offset, b + offset).normalized()
                mark = scene.addRect(bounds, QPen(Qt.PenStyle.NoPen), QColor(255, 183, 18, 135))
                mark.setZValue(2)
                self.markers.append(mark)

    @guarded
    def find(self, direction=1):
        term = self.search.text().strip()
        if not term:
            self.focus_search()
            return
        initial = self.found[0] if self.found else self.current
        pattern = re.compile(re.escape(term), 0 if self.case.isChecked() else re.IGNORECASE)
        for offset in self._progress(range(self.count + int(bool(self.found))), "正在查找"):
            i = (initial + direction * offset) % self.count
            if self.can_copy and i in self.read_pages and self.read_pages[i][1]:
                text = self.read_pages[i][0]
                resume = not offset and self.found
                if direction > 0:
                    start = self.found[1] + self.found[2] if resume else 0
                    match = pattern.search(text, start)
                else:
                    limit = self.found[1] if resume else len(text)
                    match = None
                    for match in pattern.finditer(text, 0, limit):
                        pass
                if match:
                    self.found = (i, match.start(), len(match.group()))
                    self.go(i)
                    self._highlight()
                    self.show_read_pages()
                    cursor = self.read_text.textCursor()
                    # Qt indexes UTF-16 code units, Python indexes Unicode code points.
                    cursor.setPosition(len(text[:match.start()].encode("utf-16-le")) // 2)
                    cursor.setPosition(len(text[:match.end()].encode("utf-16-le")) // 2,
                                       QTextCursor.MoveMode.KeepAnchor)
                    self.read_text.setTextCursor(cursor)
                    self.read_text.centerCursor()
                    if self.markers:
                        self.view.ensureVisible(self.markers[0], 30, 30)
                    self.statusBar().showMessage(f"第 {i + 1} 页扫描识别结果中找到匹配项。F3 继续查找", 5000)
                    return
                continue
            with closing(self.doc[i]) as page, closing(page.get_textpage()) as tp:
                count = tp.count_chars()
                if not count:
                    continue
                start = 0 if direction > 0 else count - 1
                if not offset and self.found:
                    start = self.found[1] + (self.found[2] if direction > 0 else -1)
                    if not 0 <= start < count:
                        continue
                with closing(tp.search(term, index=start, match_case=self.case.isChecked())) as search:
                    hit = search.get_next() if direction > 0 else search.get_prev()
            if hit:
                self.found = (i, *hit)
                self.go(i)
                self._highlight()
                if self.markers:
                    self.view.ensureVisible(self.markers[0], 30, 30)
                self.statusBar().showMessage(f"找到匹配项，第 {i + 1} 页    ·    F3 继续查找", 4000)
                return
        self._clear_found()
        self.statusBar().showMessage("没有匹配的文字。扫描页可先点“识别文档文字”。"
                                     if self.can_copy else "没有匹配的文字。", 5000)

    @guarded
    def copy_area(self, area):
        if self.select_mode.currentIndex() >= 3:
            if self.can_annotate:
                self._add_note(area, self.select_mode.currentText())
            return
        if not self.can_copy:
            return
        if self.select_mode.currentIndex() == 2:
            scale = self.scale * self.view.devicePixelRatioF()
            scale = min(scale, math.sqrt(12e6 / (area.width() * area.height())))
            image = QImage(max(1, round(area.width() * scale)), max(1, round(area.height() * scale)),
                           QImage.Format.Format_RGB32)
            image.fill(QColor("#15191f"))
            painter = QPainter(image)
            try:
                self.view.scene().render(painter, QRectF(image.rect()), area)
            finally:
                painter.end()
            QApplication.clipboard().setImage(image)
            self.statusBar().showMessage("已将选区图片复制到剪贴板", 3000)
            return
        selected = []
        for i, rect in self.rects.items():
            if not area.intersects(rect):
                continue
            if i in self.read_regions:
                text = self.read_pages[i][0]
                parts, last = [], 0
                for start, stop, bounds in self._scan_ranges(i):
                    if area.contains(bounds.center()):
                        if parts:
                            parts.append("\n" if "\n" in text[last:start] else " ")
                        parts.append(text[start:stop])
                        last = stop
                if parts:
                    selected.append("".join(parts))
                continue
            part = area.intersected(rect).translated(-rect.topLeft())
            with closing(self.doc[i]) as page, closing(page.get_textpage()) as tp:
                conv = self._converter(page, i)
                x, y = conv.to_page(round(part.left() * 10), round(part.top() * 10))
                x2, y2 = conv.to_page(round(part.right() * 10), round(part.bottom() * 10))
                selected.append(tp.get_text_bounded(min(x, x2), min(y, y2), max(x, x2), max(y, y2)))
        self.selection = "\n".join(selected)
        self._copy(self.selection)

    def _add_note(self, area, kind):
        hits = [i for i, rect in self.rects.items() if area.intersects(rect)]
        if len(hits) != 1:
            raise ValueError("请在一页内框选要标注的区域")
        i = hits[0]
        rect = self.rects[i]
        part = area.intersected(rect).translated(-rect.topLeft())
        with closing(self.doc[i]) as page:
            conv = self._converter(page, i)
            x, y = conv.to_page(round(part.left() * 10), round(part.top() * 10))
            x2, y2 = conv.to_page(round(part.right() * 10), round(part.bottom() * 10))
        bounds = [min(x, x2), min(y, y2), max(x, x2), max(y, y2)]
        text = ""
        if kind == "笔记":
            text, ok = QInputDialog.getMultiLineText(self, "新建笔记", "输入笔记内容")
            if not ok or not text.strip():
                return
        self.notes.append([i, kind, bounds, text.strip()])
        self.note_filter.setCurrentIndex(0)
        self._refresh_notes(save=True)
        self.side_action.setChecked(True)
        self._toggle_side()
        self.side.setCurrentWidget(self.annotation_panel)

    def _page_text(self, index):
        if self.can_copy and index in self.read_pages:
            return self.read_pages[index][0]
        return page_text(self.doc, index)

    def _copy(self, text):
        if not self.can_copy:
            return
        if text.strip():
            QApplication.clipboard().setText(text)
            self.statusBar().showMessage(f"已复制 {len(text)} 个字符", 3000)
        else:
            self.statusBar().showMessage("未发现可复制的文字。扫描页可在工具中选择“识别文档文字”。", 5000)

    @guarded
    def copy_text(self):
        if self.can_copy:
            self._copy(self._page_text(self.current))

    @guarded
    def info(self):
        fields = [("文件", self.source_path.name), ("位置", str(self.source_path.parent)),
                  ("页数", self.count), ("大小", f"{self.source_path.stat().st_size:,} 字节"),
                  ("本页", "%.1f × %.1f pt" % self.sizes[self.current])]
        meta = {} if self.source_ofd else self.doc.get_metadata_dict()
        for key, name in [("Title", "标题"), ("Author", "作者"), ("Subject", "主题"),
                          ("Producer", "生成器"), ("CreationDate", "创建日期")]:
            if meta.get(key):
                fields.append((name, meta[key]))
        dialog = QMessageBox(self)
        dialog.setWindowTitle("文档属性")
        dialog.setTextFormat(Qt.TextFormat.PlainText)
        dialog.setText("\n".join(f"{k}    {v}" for k, v in fields))
        dialog.exec()

    def _progress(self, pages, title):
        count = len(pages)
        progress = QProgressDialog(title, "取消", 0, count, self)
        progress.setWindowModality(Qt.WindowModality.WindowModal)
        progress.setMinimumDuration(450)
        try:
            for j, i in enumerate(pages):
                progress.setValue(j)
                if progress.wasCanceled():
                    raise InterruptedError("操作已取消。已完成的文件会保留。")
                yield i
        finally:
            progress.close()
            progress.deleteLater()

    def _ask_pages(self, title, *, current=False, hint=""):
        spec = str(self.current + 1) if current else f"1-{self.count}"
        text, ok = QInputDialog.getText(self, title, hint + "输入页码或范围，例如 1,3-5,8。可用 5-1 倒序。", text=spec)
        return parse_pages(text, self.count) if ok else []

    def _target(self, label, ext="pdf"):
        initial = self.source_path.with_name(f"{self.source_path.stem}_{label}.{ext}")
        path, _ = QFileDialog.getSaveFileName(
            self, "另存为新文件", str(initial),
            f"{ext.upper()} (*.{ext})", options=QFileDialog.Option.DontConfirmOverwrite)
        if not path:
            return None
        name = path if path.lower().endswith("." + ext) else path + "." + ext
        return _checked_output(name, self.preview_dir)

    def _targets(self, pages, ext):
        if len(pages) == 1:
            path = self._target(f"第{pages[0] + 1}页", ext)
            return [path] if path else []
        folder = QFileDialog.getExistingDirectory(self, "选择输出目录", str(self.source_path.parent))
        if not folder:
            return []
        base = _checked_output(folder, self.preview_dir)
        result = [base / f"{self.source_path.stem}_{i + 1:04d}.{ext}" for i in pages]
        for path in result:
            if path.exists():
                raise FileExistsError(f"该文件已存在，请另选目录。\n{path}")
        return result

    @guarded
    def save_images(self):
        pages = self._ask_pages("导出图片", current=True)
        if not pages:
            return
        kind, ok = QInputDialog.getItem(self, "导出图片", "图片格式", ["PNG", "JPG"], 0, False)
        if not ok:
            return
        dpi, ok = QInputDialog.getInt(self, "导出图片", "分辨率（DPI）", 144, 36, 600)
        if not ok:
            return
        targets = self._targets(pages, kind.lower())
        if not targets:
            return
        for i, target in self._progress(list(zip(pages, targets)), "正在导出图片"):
            export_image(self.doc, i, target, dpi, self.rotation)
        self.statusBar().showMessage(f"已导出 {len(targets)} 张图片至 {targets[0].parent}", 7000)

    @guarded
    def save_word(self):
        modes = {"版面＋可编辑文字（自动识别扫描页）": ("both", True),
                 "原页可编辑（整页识别文字与表格）": ("reflow", True),
                 "可编辑文字（自动识别扫描页）": ("text", True),
                 "可编辑文字": ("text", False),
                 "高保真版面": ("layout", False),
                 "版面＋可编辑文字": ("both", False)}
        choice, ok = QInputDialog.getItem(self, "离线转换为 Word", "导出方式", list(modes), 0, False)
        if not ok:
            return
        mode, scan = modes[choice]
        note = {"text": "导出段落及可识别的单一规则表格。混排页的插图不会保留。",
                "reflow": "按原页尺寸和文字位置排版，可还原单个清晰的横竖线框表格。"
                          "不保留插图和底色，复杂表格可能转为段落。\n"
                          "每页使用本机 GPU 重新识别，已有文字也需校对。无识别结果时保留原页图片。",
                "layout": "每页按原样渲染为图片，保留插图和表格外观，文字不可编辑。",
                "both": "每页保留原版面图片，另附可编辑文字，页数会增加。"}[mode]
        if scan and mode != "reflow":
            note += "\n优先读取文本层，仅用本机 GPU 识别无文本层的页面。\n识别结果需校对，未识别出文字的页面保留图片。"
        elif not scan and mode != "layout":
            note += "\n无文字页保留图片，不进行识别。"
        pages = self._ask_pages("离线转换为 Word", hint=note + "\n\n")
        if not pages:
            return
        target = self._target("转换", "docx")
        if target:
            with DocumentExport(self, pages, "正在导出 Word") as task:
                images = export_docx(self.doc, task, target, self.rotation, mode=mode,
                                     recognize=task.recognize if scan else None)
                summary = task.summary()
            self.statusBar().showMessage(
                f"已转换 {len(pages)} 页，嵌入 {images} 张整页图片。文件保存在 {target}", 8000)
            dialog = QMessageBox(self)
            dialog.setWindowTitle("转换完成")
            dialog.setTextFormat(Qt.TextFormat.PlainText)
            dialog.setText(f"共转换 {len(pages)} 页，嵌入 {images} 张整页图片。{summary}\n{target}")
            opened = dialog.addButton("打开文件", QMessageBox.ButtonRole.ActionRole)
            folder = dialog.addButton("打开所在目录", QMessageBox.ButtonRole.ActionRole)
            next_file = dialog.addButton("继续转换…", QMessageBox.ButtonRole.ActionRole)
            dialog.setDefaultButton(dialog.addButton(QMessageBox.StandardButton.Close))
            dialog.exec()
            clicked = dialog.clickedButton()
            dialog.deleteLater()
            if clicked in (opened, folder):
                dest = target if clicked is opened else target.parent
                if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(dest))):
                    raise OSError(f"文件已经导出，系统无法打开 {dest}。")
            elif clicked is next_file:
                path, _ = QFileDialog.getOpenFileName(self, "继续转换文档", str(self.source_path.parent),
                                                       "文档 (*.pdf *.ofd *.ai)")
                if path:
                    group = self.host or open_document(path, self.parentWidget())
                    reader = group.open_path(path)
                    if reader.can_copy:
                        QTimer.singleShot(0, reader.save_word)
                    else:
                        raise ValueError("该文档不允许复制。")

    @guarded
    def save_text(self):
        choice, ok = QInputDialog.getItem(self, "导出纯文本", "提取方式",
                                          ["自动识别扫描页", "仅读取文本层"], 0, False)
        if not ok:
            return
        scan = choice == "自动识别扫描页"
        hint = "优先读取文本层，仅用本机 GPU 识别无文本层的页面。\n识别结果请校对。\n\n" if scan else ""
        pages = self._ask_pages("导出纯文本", hint=hint)
        if not pages:
            return
        target = self._target("文字", "txt")
        if target:
            with DocumentExport(self, pages, "正在导出纯文本") as task:
                found = export_text(self.doc, task, target, self.rotation,
                                    recognize=task.recognize if scan else None)
                summary = task.summary()
            message = f"共 {len(pages)} 页，已提取其中 {found} 页文字。{summary}\n{target}"
            self.statusBar().showMessage(f"已导出文字至 {target}", 7000)
            if summary or found < len(pages):
                dialog = QMessageBox(self)
                dialog.setWindowTitle("导出完成")
                dialog.setTextFormat(Qt.TextFormat.PlainText)
                dialog.setText(message)
                dialog.exec()
                dialog.deleteLater()

    @guarded
    def extract(self):
        pages = self._ask_pages("按指定顺序提取页面，保留当前旋转角度")
        if not pages:
            return
        target = self._target("提取")
        if target:
            compose_pdf(target, [(self.path, pages)], self.rotation)
            self.statusBar().showMessage(f"已提取 {len(pages)} 页至 {target}", 7000)

    @guarded
    def split_pdf(self):
        pages = self._ask_pages("将每页另存为独立的 PDF")
        if not pages:
            return
        targets = self._targets(pages, "pdf")
        if not targets:
            return
        with PdfReader(self.path) as reader:
            if reader.is_encrypted:
                raise ValueError("暂不支持拆分加密 PDF")
            for i, target in self._progress(list(zip(pages, targets)), "正在拆分 PDF"):
                with PdfWriter() as writer:
                    writer.add_page(reader.pages[i])
                    writer.pages[0].rotate(self.rotation)
                    with new_file(target) as out:
                        writer.write(out)
        self.statusBar().showMessage(f"已拆分为 {len(targets)} 份 PDF", 7000)

    @guarded
    def merge(self):
        files, _ = QFileDialog.getOpenFileNames(
            self, "选择追加到当前文档末尾的 PDF", str(self.source_path.parent), "PDF (*.pdf)")
        if not files:
            return
        sources = [self.path, *map(Path, files)]
        summary = "\n".join(f"{i + 1}. {path.name}" for i, path in enumerate([self.source_path, *sources[1:]]))
        if QMessageBox.question(self, "合并顺序", "按以下顺序合并原始页面？\n" + summary) != QMessageBox.StandardButton.Yes:
            return
        target = self._target("合并")
        if target:
            compose_pdf(target, [(p, None) for p in sources])
            self.statusBar().showMessage(f"已合并至 {target}", 7000)

    @guarded
    def batch_print(self, invoice=False):
        if invoice and self.classic:
            from invoice import show
            return show(self, str(self.path))
        from batch import BatchDialog
        dialog = BatchDialog([str(self.path)], self, mode="print")
        if invoice:
            dialog._print_preset(1, 2)
        dialog.exec()
        dialog.deleteLater()

    @guarded
    def print_doc(self):
        printer = QPrinter(QPrinter.PrinterMode.HighResolution)
        printer.setDocName(self.source_path.name)
        dialog = QPrintDialog(printer, self)
        dialog.setMinMax(1, self.count)
        for option in ("PrintPageRange", "PrintCurrentPage"):
            dialog.setOption(getattr(QAbstractPrintDialog.PrintDialogOption, option))
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        if printer.outputFileName() and _checked_output(printer.outputFileName(), self.preview_dir).exists():
            raise FileExistsError("请使用新的文件名，避免覆盖现有文件。")
        pages = list(range(self.count))
        if printer.printRange() == QPrinter.PrintRange.CurrentPage:
            pages = [self.current]
        elif printer.printRange() == QPrinter.PrintRange.PageRange:
            pages = list(range(max(0, printer.fromPage() - 1), min(self.count, printer.toPage())))
        if printer.pageOrder() == QPrinter.PageOrder.LastPageFirst:
            pages.reverse()
        print_pages(self.doc, printer, pages, self.rotation)
        self.statusBar().showMessage("已提交打印任务", 4000)

    def closeEvent(self, event):
        if hasattr(self, "render_timer"):
            self.clear_read_pages()
            self.settings.setValue(self.key + "/page", self.current)
            self.render_timer.stop()
            self.resize_timer.stop()
        if getattr(self, "doc", None):
            self.doc.close()
            self.doc = None
        if self.temp_ofd is not None:
            self.temp_ofd.cleanup()
            self.temp_ofd = None
        super().closeEvent(event)


class StartPage(QWidget):
    """A document-free tab. No PDF or OFD resources are held here."""
    def __init__(self, group):
        super().__init__()
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.group = group
        if group.classic:
            self.setStyleSheet("""
              QLabel {color:#24354a;}
              QListWidget {background:#fff; color:#24354a; border:1px solid #d6e0ed;}
              QListWidget::item:selected {background:#dfeeff; color:#194b96;}
              QToolButton {background:#e1ecfa; color:#234a88; border:0; padding:6px 12px;}
              QToolButton:hover {background:#cddff7;}
              QToolButton:disabled {color:#8795ab;}
            """)
        self.setWindowTitle("新建标签  ·  文档阅读器")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(32, 26, 32, 26)
        actions = QHBoxLayout()
        title = QLabel("最近阅读文档")
        title.setStyleSheet("font-size:20px;font-weight:600;")
        actions.addWidget(title)
        actions.addStretch()
        self.clear = QToolButton()
        self.clear.setText("清除记录")
        self.clear.clicked.connect(group._clear_recent)
        actions.addWidget(self.clear)
        layout.addLayout(actions)
        self.items = QListWidget()
        self.items.setSpacing(4)
        self.items.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.items.setTextElideMode(Qt.ElideMiddle)
        self.items.setStyleSheet("QListWidget::item {padding:10px;}")
        self.items.itemActivated.connect(lambda item: group._try_open(item.data(Qt.ItemDataRole.UserRole)))
        layout.addWidget(self.items, 1)
        open_button = QToolButton()
        open_button.setText("打开文档…  Ctrl+O")
        open_button.setStyleSheet("padding:10px 22px;background:#147c69;color:white;")
        open_button.clicked.connect(group._pick)
        layout.addWidget(open_button, 0, Qt.AlignmentFlag.AlignCenter)
        for shortcut, handler in (("Ctrl+O", group._pick), ("Ctrl+N", group.new_tab),
                                  ("Ctrl+W", lambda: group.close_tab(group.tabs.indexOf(self))),
                                  ("Esc", self.exit_fullscreen)):
            action = QAction(self)
            action.setShortcut(shortcut)
            action.triggered.connect(handler)
            self.addAction(action)
        self.refresh()

    def exit_fullscreen(self):
        if self.group.isFullScreen():
            (self.group.showMaximized if getattr(self.group, "_was_maximized", False)
             else self.group.showNormal)()

    def refresh(self):
        self.items.clear()
        for path in self.group.history_paths():
            row = QListWidgetItem(f"{Path(path).name}\n{Path(path).parent}", self.items)
            row.setData(Qt.ItemDataRole.UserRole, path)
            row.setToolTip(path)
        self.clear.setEnabled(bool(self.items.count()) and hasattr(self.group.parentWidget(), "update_recent"))
        if not self.items.count():
            blank = QListWidgetItem("暂无最近阅读记录。可拖入 PDF、OFD 或兼容 PDF 的 AI 文件。", self.items)
            blank.setFlags(Qt.ItemFlag.NoItemFlags)


class PdfTabs(QMainWindow):
    """Group readers without sharing their document handles or view state."""

    def __init__(self, parent=None):
        super().__init__(parent, Qt.WindowType.Window)
        self.classic = getattr(parent, "config", {}).get("classic", False)
        if self.classic:
            self.setObjectName("pdfGroup")
            self.setStyleSheet("QMainWindow#pdfGroup {background:#f6f9fc;}")
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.resize(QSize(1180, 850).boundedTo(self.screen().availableGeometry().size() - QSize(36, 72)))
        self.setAcceptDrops(True)
        self.tabs = QTabWidget(self)
        self.tabs.setDocumentMode(True)
        self.tabs.setMovable(True)
        self.tabs.setTabsClosable(True)
        self.tabs.setElideMode(Qt.TextElideMode.ElideMiddle)
        self.tabs.tabCloseRequested.connect(self.close_tab)
        self.tabs.currentChanged.connect(self._changed)
        bar = self.tabs.tabBar()
        bar.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        bar.customContextMenuRequested.connect(self._menu)
        self.tabs.setObjectName("pdfTabs")
        self.tabs.setStyleSheet("""
          QTabWidget#pdfTabs::pane {border:0; background:#f6f9fc;}
          QTabWidget#pdfTabs::tab-bar {background:#f6f9fc;}
          QTabBar::tab {min-width:67px; padding:5px 12px; color:#344354; background:#f3f6f9; border:0;}
          QTabBar::tab:selected {background:#487dd3; color:white; border:0;}
          QWidget#pdfCorner {background:#f6f9fc;}
          #pdfCorner QToolButton {color:#304459; background:#f6f9fc; padding:5px 8px; border:0;}
          #pdfCorner QToolButton:hover {background:#e3effc;}
        """ if self.classic else """
          QTabBar::tab {min-width: 67px; padding: 7px 12px; border-radius: 4px;}
          QTabBar::tab:selected {background: #284740; color: #8ce9cf;}
        """)
        self.setCentralWidget(self.tabs)
        corner = QWidget()
        corner.setObjectName("pdfCorner")
        row = QHBoxLayout(corner)
        row.setContentsMargins(3, 1, 8, 1)
        add = QToolButton()
        add.setText("＋ 新建标签")
        add.clicked.connect(self.new_tab)
        row.addWidget(add)
        history = QToolButton()
        history.setText("最近阅读")
        menu = QMenu(history)
        menu.aboutToShow.connect(lambda: self._recent_menu(menu))
        history.setMenu(menu)
        history.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        row.addWidget(history)
        self.tabs.setCornerWidget(corner)

    def history_paths(self):
        return [str(path) for path in getattr(self.parentWidget(), "recent", [])
                if Path(path).suffix.lower() in (".pdf", ".ai", ".ofd")]

    def _pick(self):
        paths, _ = QFileDialog.getOpenFileNames(self, "打开文档", "", "文档 (*.pdf *.ofd *.ai)")
        for path in paths:
            self._try_open(path)

    def new_tab(self):
        for i in range(self.tabs.count()):
            item = self.tabs.widget(i)
            if isinstance(item, StartPage):
                self.tabs.setCurrentIndex(i)
                item.refresh()
                return item
        start = StartPage(self)
        self.tabs.setCurrentIndex(self.tabs.addTab(start, "新建标签"))
        return start

    def update_label(self, reader):
        n = self.tabs.indexOf(reader)
        if n != -1:
            self.tabs.setTabText(n, ("* " if reader.pending_annotations else "")
                                 + reader.source_path.name.replace("&", "&&"))

    def _changed(self, index):
        reader = self.tabs.widget(index)
        if reader:
            self.setWindowTitle(reader.windowTitle())
            if isinstance(reader, StartPage):
                reader.refresh()
                return
            reader.full_action.setText("退出全屏" if self.isFullScreen() else "全屏阅读")
            reader.pin.setChecked(bool(self.windowFlags() & Qt.WindowType.WindowStaysOnTopHint))
            reader._queue()

    def _recent_menu(self, menu):
        menu.clear()
        owner = self.parentWidget()
        for item in self.history_paths():
            menu.addAction(item.replace("&", "&&"), lambda _=False, p=item: self._try_open(p))
        if menu.isEmpty():
            menu.addAction("暂无最近阅读记录").setEnabled(False)
        elif hasattr(owner, "update_recent"):
            menu.addSeparator()
            menu.addAction("清除文档历史", self._clear_recent)

    def _clear_recent(self):
        owner = self.parentWidget()
        owner.recent = [p for p in owner.recent if Path(p).suffix.lower() not in (".pdf", ".ai", ".ofd")]
        owner.settings.setValue("recent", owner.recent)
        owner.update_recent()
        for i in range(self.tabs.count()):
            start = self.tabs.widget(i)
            if isinstance(start, StartPage):
                start.refresh()

    @guarded
    def _try_open(self, path):
        return self.open_path(path)

    def open_path(self, path):
        src = Path(path).resolve()
        start = self.tabs.currentWidget()
        for i in range(self.tabs.count()):
            reader = self.tabs.widget(i)
            if isinstance(reader, PdfWindow) and reader.source_path == src:
                self.tabs.setCurrentIndex(i)
                if isinstance(start, StartPage):
                    self.close_tab(self.tabs.indexOf(start))
                return reader
        tmp = None
        try:
            target = src
            if src.suffix.lower() == ".ofd":
                import ofd
                tmp = tempfile.TemporaryDirectory(prefix=OFD_PREFIX)
                target = Path(tmp.name) / f"{src.stem}.pdf"
                ofd.convert(str(src), str(target))
            reader = PdfWindow(str(target), self, source_ofd=src if tmp else None)
            reader.linked |= Path(path).is_symlink()
        except Exception:
            if tmp is not None:
                tmp.cleanup()
            raise
        if tmp is not None:
            reader.temp_ofd = tmp
            reader.setWindowTitle(f"{src.name}  ·  OFD 静态预览，复杂排版、印章与签名请以原件为准")
        self.adopt(reader)
        if isinstance(start, StartPage):
            self.close_tab(self.tabs.indexOf(start))
        owner = self.parentWidget()
        if hasattr(owner, "record"):
            owner.record(str(src))
        return reader

    def adopt(self, reader):
        reader.host = self
        reader.setWindowFlags(Qt.WindowType.Widget)
        n = self.tabs.addTab(reader, reader.source_path.name.replace("&", "&&"))
        self.tabs.setTabToolTip(n, str(reader.source_path))
        self.tabs.setCurrentIndex(n)
        reader.show()
        self._changed(n)
        self.update_label(reader)

    def close_tab(self, index):
        reader = self.tabs.widget(index)
        if reader:
            if isinstance(reader, PdfWindow):
                if not reader.confirm_close():
                    return False
                reader.host = None
            self.tabs.removeTab(index)
            reader.close()
        if not self.tabs.count():
            self.close()
        return True

    def detach(self, index):
        reader = self.tabs.widget(index)
        if not isinstance(reader, PdfWindow):
            return None
        target = PdfTabs(self.parentWidget())
        self.tabs.removeTab(index)
        target.adopt(reader)
        target.move(self.pos() + QPoint(26, 24))
        target.show()
        if not self.tabs.count():
            self.close()
        return target

    def _menu(self, pos):
        bar = self.tabs.tabBar()
        index = bar.tabAt(pos)
        if index < 0:
            return
        menu = QMenu(self)
        if isinstance(self.tabs.widget(index), PdfWindow):
            menu.addAction("用新窗口打开", lambda: self.detach(index))
        menu.addAction("关闭标签", lambda: self.close_tab(index))
        menu.addAction("关闭其他标签", lambda: self.close_others(index))
        menu.exec(bar.mapToGlobal(pos))
        menu.deleteLater()

    def close_others(self, index):
        if 0 <= index < self.tabs.count():
            for other in reversed(range(self.tabs.count())):
                if other != index and not self.close_tab(other):
                    break

    def dragEnterEvent(self, event):
        if any(u.isLocalFile() and Path(u.toLocalFile()).suffix.lower() in (".pdf", ".ofd", ".ai")
               for u in event.mimeData().urls()):
            event.acceptProposedAction()

    def dropEvent(self, event):
        for url in event.mimeData().urls():
            if url.isLocalFile() and Path(url.toLocalFile()).suffix.lower() in (".pdf", ".ofd", ".ai"):
                self._try_open(url.toLocalFile())
        event.acceptProposedAction()

    def closeEvent(self, event):
        docs = [self.tabs.widget(i) for i in range(self.tabs.count())
                if isinstance(self.tabs.widget(i), PdfWindow)]
        if len(docs) > 1 and docs[0].settings.value("askCloseTabs", True, type=bool) and QMessageBox.question(
                self, "关闭文档", f"确认关闭此窗口的 {len(docs)} 个文档？"
                "\n可在工具菜单关闭多标签询问。批注写回需单独确认。") != QMessageBox.StandardButton.Yes:
            event.ignore()
            return
        if any(not reader.confirm_close() for reader in docs):
            event.ignore()
            return
        while self.tabs.count():
            reader = self.tabs.widget(0)
            self.tabs.removeTab(0)
            if isinstance(reader, PdfWindow):
                reader.host = None
            reader.close()
        super().closeEvent(event)


def open_document(path, parent=None, *, separate=False):
    """Open a PDF, PDF-compatible AI or static OFD preview in its owner's tab group."""
    host = None
    if not separate:
        host = next((w for w in QApplication.topLevelWidgets()
                     if isinstance(w, PdfTabs) and w.parentWidget() is parent and w.isVisible()
                     and w.tabs.count()), None)
    host = host or PdfTabs(parent)
    try:
        host.open_path(path)
    except Exception:
        if not host.tabs.count():
            host.close()
        raise
    if host.isMinimized():
        host.showNormal()
    host.show()
    host.raise_()
    host.activateWindow()
    return host

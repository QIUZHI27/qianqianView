"""Explicit, checked write-back of PDF annotations. No other document is replaced."""
from __future__ import annotations

import os
import shutil
import stat
import tempfile
from pathlib import Path

from pypdf import PdfReader
import pypdfium2 as pdfium

import pdfnotes


def stamp(path):
    item = Path(path).stat()
    return item.st_dev, item.st_ino, item.st_size, item.st_mtime_ns


def check(path, expected):
    path = Path(path)
    if path.suffix.lower() != ".pdf" or path.is_symlink() or not path.is_file():
        raise ValueError("仅支持常规 PDF 原件。请另存为 PDF。")
    if stamp(path) != expected:
        raise ValueError("打开后原件已被修改，取消写回。请重新打开文档。")
    mode = path.stat()
    if not mode.st_mode & stat.S_IWRITE or mode.st_nlink > 1:
        raise ValueError("文件只读或有多个硬链接，请另存为 PDF。")
    with path.open("rb") as f, PdfReader(f) as reader:
        if reader.is_encrypted:
            raise ValueError("加密文档不支持写回原件。")
        root = reader.root_object
        if root.get("/Perms") or "/AcroForm" in root:
            raise ValueError("含表单或签章信息的文档不支持写回原件。请另存副本。")
        if any(ref.get_object().get("/FT") == "/Sig"
               for page in reader.pages for ref in (page.annotations or ())):
            raise ValueError("签名字段不支持写回，请另存副本。")


def _backup(path):
    base = path.with_name(path.name + ".original.bak")
    for i in range(10000):
        backup = base if i == 0 else base.with_name(f"{base.stem}.{i}.bak")
        try:
            out = backup.open("xb")
        except FileExistsError:
            continue
        try:
            with out, path.open("rb") as source:
                shutil.copyfileobj(source, out)
                out.flush()
                os.fsync(out.fileno())
            if path.stat().st_size != backup.stat().st_size:
                raise OSError("备份尺寸不符，未更改原件。")
            return backup
        except BaseException:
            backup.unlink(missing_ok=True)
            raise
    raise FileExistsError("没有可用的备份文件名。")


def replace(reader, save):
    """Preflight, write a candidate on the same volume, verify and replace atomically."""
    path = reader.path
    if reader.source_ofd or reader.source_path != path or reader.linked or not reader.can_annotate:
        raise ValueError("此文档不能写回原件。")
    check(path, reader.source_stamp)
    with tempfile.TemporaryDirectory(prefix="千千看图-批注-", dir=path.parent) as tmp:
        result = Path(tmp) / "checked.pdf"
        save(path, result, reader.notes, {}, changes=reader.changes)
        embedded, warning = pdfnotes.read_embedded(result)
        expected = list(note for _, note in reader._all_notes())
        def comparable(notes):
            return sorted((i, kind, tuple(round(v, 3) for v in bounds), text)
                          for i, kind, bounds, text in notes)
        if warning or comparable(embedded.values()) != comparable(expected):
            raise ValueError("批注回读与预期不符，未写入原件。")
        with pdfium.PdfDocument(result) as doc:
            if len(doc) != reader.count or any(
                    doc.get_page_size(i) != size for i, size in enumerate(reader.sizes)):
                raise ValueError("回读时文档页数或尺寸变化，未写入原件。")
        if stamp(path) != reader.source_stamp:
            raise ValueError("生成新 PDF 时原件有变化，已取消。")
        backup = _backup(path)
        # Release the file only for the atomic rename. Keep a working document if it fails.
        reader.doc.close()
        try:
            if stamp(path) != reader.source_stamp:
                raise ValueError("原件发生变化，已取消写回。")
            os.replace(result, path)
        except BaseException:
            reader.doc = pdfium.PdfDocument(pdfnotes.preview_bytes(backup, reader.changes)
                                            if None in reader.changes.values() else backup.read_bytes())
            raise
        reader.doc = pdfium.PdfDocument(path)
        return backup, embedded


"""Read PDF markup and apply local edits to a cloned document only."""
from __future__ import annotations

import hashlib
from io import BytesIO
import math

from pypdf import PdfReader, PdfWriter
from pypdf.generic import NameObject, TextStringObject


KINDS = {"/Text": "笔记", "/Highlight": "高亮", "/Underline": "下划线"}


def _read_note(page, position, annotation):
    kind = KINDS.get(annotation.get("/Subtype"))
    if not kind:
        return None
    bounds = [float(n) for n in annotation.get("/Rect", ())]
    if len(bounds) != 4 or not all(math.isfinite(n) and abs(n) < 1e8 for n in bounds):
        return None
    text = str(annotation.get("/Contents", ""))
    note = [page, kind, bounds, text]
    # A stale local change must not affect a different mark in a revised PDF.
    fingerprint = hashlib.sha256(repr(note).encode("utf-8", "replace")).hexdigest()[:24]
    return f"{page}:{position}:{fingerprint}", note


def read_embedded(path):
    result = {}
    skipped = 0
    with path.open("rb") as source, PdfReader(source) as reader:
        if reader.is_encrypted:
            return {}, "加密 PDF 仅支持本地批注"
        for page, obj in enumerate(reader.pages):
            for pos, ref in enumerate(obj.annotations or ()):
                try:
                    entry = _read_note(page, pos, ref.get_object())
                except (TypeError, ValueError, KeyError, OverflowError):
                    skipped += 1
                    continue
                if entry:
                    key, note = entry
                    result[key] = note
    return result, (f"有 {skipped} 条异常批注未读取" if skipped else "")


def apply_edits(writer, changes):
    """Changes map original annotation keys to comments or None for deletion."""
    if not changes:
        return
    pending = set(changes)
    for page in {int(key.split(":", 1)[0]) for key in changes}:
        annotations = writer.pages[page].annotations
        if not annotations:
            continue
        removed, popups = set(), set()
        for position, ref in enumerate(annotations):
            obj = ref.get_object()
            entry = _read_note(page, position, obj)
            if not entry or entry[0] not in pending:
                continue
            key, _ = entry
            pending.remove(key)
            if changes[key] is None:
                removed.add(position)
                if "/Popup" in obj:
                    popup = obj["/Popup"]
                    popups.add(id(popup))
            else:
                obj[NameObject("/Contents")] = TextStringObject(changes[key])
                # A rich text value can override the updated plain-text comment.
                obj.pop("/RC", None)
        for position in reversed(range(len(annotations))):
            if position in removed or id(annotations[position].get_object()) in popups:
                del annotations[position]
    if pending:
        raise ValueError("原文件的批注已变化，请重新打开文档。")


def preview_bytes(path, changes):
    """Regenerate only after deleting/restoring embedded marks, preserving all other artwork."""
    with path.open("rb") as source, PdfReader(source) as reader, PdfWriter() as writer:
        writer.clone_document_from_reader(reader)
        apply_edits(writer, changes)
        output = BytesIO()
        writer.write(output)
        return output.getvalue()

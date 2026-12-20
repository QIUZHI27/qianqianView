"""Local inference on DirectML. No network or CPU-only retry."""

from pathlib import Path
from functools import lru_cache
from PIL import Image, ImageChops, ImageFilter
import numpy as np

ROOT = Path(__file__).resolve().parent / "models"
PROFILE = None


@lru_cache(maxsize=3)
def model(name):
    import onnxruntime as ort

    if "DmlExecutionProvider" not in ort.get_available_providers():
        raise RuntimeError("未找到 DirectML，无法使用 GPU。请检查显卡驱动。")
    opts = ort.SessionOptions()
    opts.enable_mem_pattern = False
    opts.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
    opts.log_severity_level = 3
    if PROFILE:
        opts.enable_profiling = True
        opts.profile_file_prefix = str(Path(PROFILE) / name)
    sess = ort.InferenceSession(
        str(ROOT / (name + ".onnx")),
        sess_options=opts,
        providers=[("DmlExecutionProvider", {"device_id": 0})],
    )
    sess.disable_fallback()
    if sess.get_providers()[0] != "DmlExecutionProvider":
        raise RuntimeError("GPU 初始化失败，未开始推理。")
    return sess


def run(net, array):
    inp = np.ascontiguousarray(array.transpose(2, 0, 1)[None], dtype=np.float32)
    return net.run([net.get_outputs()[0].name], {net.get_inputs()[0].name: inp})[0][0]


def normalize(a):
    return (a - [0.485, 0.456, 0.406]) / [0.229, 0.224, 0.225]


def remove_background(image):
    rgb = image.convert("RGB").resize((320, 320), Image.Resampling.LANCZOS)
    data = np.asarray(rgb, dtype=np.float32)
    m = run(model("u2netp"), normalize(data / max(float(data.max()), 1)))[0]
    if not np.isfinite(m).all() or np.ptp(m) < 1e-6:
        raise ValueError("没能分辨主体与背景，请换一张对比更清晰的图片。")
    m = ((m - m.min()) * (255 / np.ptp(m))).clip(0, 255).astype("uint8")
    alpha = Image.fromarray(m).resize(image.size, Image.Resampling.LANCZOS)
    out = image.convert("RGBA")
    out.putalpha(ImageChops.multiply(alpha, out.getchannel("A")))
    return out


def components(mask):
    """Merge overlapping horizontal runs between adjacent rows of a detector mask."""
    previous, result = [], []
    for y, line in enumerate(mask):
        dif = np.diff(np.asarray(line, dtype=np.int8), prepend=0, append=0)
        current = []
        for left, right in zip(np.flatnonzero(dif == 1), np.flatnonzero(dif == -1)):
            left, right = int(left), int(right)
            hits = [b for l, r, b in previous if r >= left and l <= right]
            if not hits:
                box = [left, y, right, y + 1]
                result.append(box)
            else:
                box = hits[0]
                for other in hits[1:]:
                    if other is box or not other[2]:
                        continue
                    box[:3] = (
                        min(box[0], other[0]),
                        min(box[1], other[1]),
                        max(box[2], other[2]),
                    )
                    other[2] = 0
                    for item in previous + current:
                        if item[2] is other:
                            item[2] = box
                box[0], box[2], box[3] = min(box[0], left), max(box[2], right), y + 1
            current.append([left, right, box])
        previous = current
    rows = []
    for box in sorted(result, key=lambda b: b[1] + b[3]):
        if box[2] - box[0] < 4 or box[3] - box[1] < 3:
            continue
        if not rows or (box[1] + box[3]) / 2 > rows[-1][0][3]:
            rows.append([])
        rows[-1].append(box)
    return [box for row in rows for box in sorted(row, key=lambda b: b[0])]


def recognize(image, *, regions=None):
    """Optionally record each text run as Python offsets and unit page bounds."""
    rgb = Image.new("RGB", image.size, "white")
    rgba = image.convert("RGBA")
    rgb.paste(rgba, (0, 0), rgba)
    ratio = min(2, 1280 / max(rgb.size))
    w, h = (max(32, round(v * ratio / 32) * 32) for v in rgb.size)
    inp = np.asarray(rgb.resize((w, h)), dtype=np.float32)[:, :, ::-1] / 255.0
    prob = run(model("ch_PP-OCRv4_det_infer"), normalize(inp))[0]
    mask = Image.fromarray((prob > 0.3).astype("uint8")).filter(
        ImageFilter.MaxFilter(3)
    )
    boxes = components(np.asarray(mask))
    rec = model("ch_PP-OCRv4_rec_infer")
    table = (
        [""] + rec.get_modelmeta().custom_metadata_map["character"].splitlines() + [" "]
    )
    lines, bottom, length = [], -1, 0
    for l, t, r, b in boxes:
        if prob[t:b, l:r].max() < 0.65:
            continue
        pad = max(2, (b - t) * 0.43)
        bounds = (
            max(0, (l - pad) * rgb.width / w),
            max(0, (t - pad) * rgb.height / h),
            min(rgb.width, (r + pad) * rgb.width / w),
            min(rgb.height, (b + pad) * rgb.height / h),
        )
        crop = rgb.crop(bounds)
        rw = max(8, min(1536, round(48 * crop.width / max(1, crop.height))))
        tensor = np.zeros((48, max(320, ((rw + 63) // 64) * 64), 3), np.float32)
        tensor[:, :rw] = np.asarray(crop.resize((rw, 48)))[:, :, ::-1] / 127.5 - 1
        out = run(rec, tensor)
        ids = out.argmax(axis=-1)
        chars = [
            (table[int(i)], out[j, i])
            for j, i in enumerate(ids)
            if 0 < i < len(table) and (j == 0 or i != ids[j - 1])
        ]
        if chars and np.mean([v for _, v in chars]) > 0.45:
            value = "".join(c for c, _ in chars).strip()
            if not value:
                continue
            if lines:
                length += 1  # The separator is one space or one newline.
            if regions is not None:
                rect = (bounds[0] / rgb.width, bounds[1] / rgb.height,
                        bounds[2] / rgb.width, bounds[3] / rgb.height)
                regions.append((length, length + len(value), rect))
            length += len(value)
            if lines and (t + b) / 2 < bottom:
                lines[-1] += " " + value
            else:
                lines.append(value)
            bottom = b
    return "\n".join(lines)

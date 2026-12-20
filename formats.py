"""Additional raster decoders and color management used by the viewer."""

import io
import math
from pathlib import Path

from PIL import Image, ImageCms

CODECS = {
    "wdp": "jpegxr",
    "hdp": "jpegxr",
    "jxr": "jpegxr",
    "jxl": "jpegxl",
    "jls": "jpegls",
    "hdr": "rgbe",
    "rgbe": "rgbe",
    "exr": "exr",
}
EXTRA = set(CODECS) | {"psb", "pcd", "tbi", "wbmp", "svgz"}
LIMIT = 64_000_000


def check_size(width, height):
    if min(width, height) <= 0 or width * height > LIMIT:
        raise ValueError("尺寸无效或超过扩展解码器的 6400 万像素上限。")


def bitmap(path):
    with open(path, "rb") as f:
        if f.read(2) != b"\0\0":
            raise ValueError("仅支持 WBMP 类型 0。")

        def integer():
            n = 0
            for _ in range(5):
                raw = f.read(1)
                if not raw:
                    break
                n = (n << 7) | (raw[0] & 127)
                if not raw[0] & 128:
                    return n
            raise ValueError("WBMP 尺寸字段错误。")

        w, h = integer(), integer()
        check_size(w, h)
        return Image.frombytes("1", (w, h), f.read((w + 7) // 8 * h))


def pixels(array):
    import numpy as np

    if array.ndim == 3 and array.shape[-1] == 1:
        array = array[..., 0]
    if array.ndim not in (2, 3) or (array.ndim == 3 and array.shape[-1] not in (2, 3, 4)):
        raise ValueError("不支持该图像的通道排列。")
    if array.dtype.kind == "f":
        # SDR preview. Linear light -> sRGB. Do not gamma-correct the alpha channel.
        out = np.empty(array.shape, dtype=np.uint8)
        for i in range(0, len(array), 128):
            block = array[i : i + 128]
            x = np.nan_to_num(block.astype("f4")).clip(0, 1)
            linear = x.copy()
            x = np.where(x <= 0.0031308, x * 12.92, 1.055 * x ** (1 / 2.4) - 0.055)
            if x.ndim == 3 and x.shape[-1] in (2, 4):
                x[..., -1] = linear[..., -1]
            out[i : i + 128] = np.rint(x * 255)
        array = out
    elif array.dtype == np.uint16:
        array = (array >> 8).astype(np.uint8)
    elif array.dtype != np.uint8:
        raise ValueError("不支持该通道位深。")
    return Image.fromarray(array)


def floatmap(path):
    import numpy as np

    with open(path, "rb") as f:
        sig = f.readline(20).strip()
        if sig not in (b"PF", b"Pf"):
            raise ValueError("无效的 PFM 标识。")
        w, h = map(int, f.readline(128).split())
        check_size(w, h)
        scale = float(f.readline(128))
        if not scale or not math.isfinite(scale):
            raise ValueError("无效的 PFM 比例。")
        c = 3 if sig == b"PF" else 1
        a = np.fromfile(f, dtype="<f4" if scale < 0 else ">f4", count=w * h * c)
        return pixels(a.reshape(h, w, c)[::-1] * abs(scale))


def extra_image(path, ext):
    import imagecodecs as codec

    if Path(path).stat().st_size > 256 * 1024**2:
        raise ValueError("扩展解码器仅支持 256 MiB 以内的文件。")
    data = Path(path).read_bytes()
    key = CODECS[ext]
    info = getattr(codec, key + "_info")(data)
    shape = info["shape"]
    if len(shape) not in (2, 3) or info.get("planar") or info.get("frames", 1) != 1:
        raise ValueError("仅支持单幅、非平面的扩展格式图像。")
    check_size(shape[1], shape[0])
    if math.prod(shape) * info["dtype"].itemsize > 512 * 1024**2:
        raise ValueError("图像解码内存需求超过限制。")
    out = pixels(getattr(codec, key + "_decode")(data))
    if info.get("iccprofile"):
        out.info["icc_profile"] = info["iccprofile"]
    return out


def photoshop_preview(path, full):
    from thumbs_win import preview
    from PySide6.QtGui import QImage
    from images import pillow

    w, h, data = preview(path, 2048 if full else 168)
    out = pillow(QImage(data, w, h, 4 * w, QImage.Format_ARGB32_Premultiplied))
    out.format = "Photoshop 预览"
    return out


def managed(img, enabled=True):
    profile = img.info.get("icc_profile")
    if not enabled or not profile:
        return img.convert("RGBA"), ""
    try:
        if len(profile) > 16 * 1024**2:
            raise ValueError("ICC 配置过大")
        src = ImageCms.ImageCmsProfile(io.BytesIO(profile))
        base = img if img.mode in ("CMYK", "L", "RGB", "LAB") else img.convert("RGB")
        rgb = ImageCms.profileToProfile(base, src, ImageCms.createProfile("sRGB"), outputMode="RGB")
        out = rgb.convert("RGBA")
        if "A" in img.getbands() or "transparency" in img.info:
            out.putalpha(img.convert("RGBA").getchannel("A"))
        return out, "ICC → sRGB"
    except (OSError, TypeError, ValueError, ImageCms.PyCMSError):
        return img.convert("RGBA"), "ICC 未应用"

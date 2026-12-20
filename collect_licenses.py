r"""Collect notices from the build venv. Existing matching records work offline.

Run with .venv\Scripts\python.exe collect_licenses.py after installing dependencies.
Only --fetch requests missing public license records. Never executes downloaded code.
Provide a new --output directory to keep an older report intact after version changes.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import platform
import re
import struct
import sys
import zlib
from importlib.metadata import distributions
from pathlib import Path
from urllib.request import Request, urlopen


ROOT = Path(__file__).resolve().parent
RUNTIME = {"numpy", "pillow", "pillow-heif", "pypdf", "pypdfium2", "pyside6-essentials",
           "shiboken6", "rawpy", "send2trash", "onnxruntime-directml", "imagecodecs"}
BUILD = {"altgraph", "pyinstaller", "pyinstaller-hooks-contrib", "pefile",
         "setuptools", "pywin32-ctypes", "wheel", "pip"}
GITHUB = "https://raw.githubusercontent.com/"
QT = "qt/qtbase/v6.12.1/LICENSES/"
DECLARATIONS = {
    "Qt/LGPL-3.0-only.txt": (QT+"LGPL-3.0-only.txt", "da7eabb7bafdf7d3ae5e9f223aa5bdc1eece45ac569dc21b3b037520b4464768"),
    "Qt/GPL-3.0-only.txt": (QT+"GPL-3.0-only.txt", "8ceb4b9ee5adedde47b31e975c1d90c73ad27b6b165a1dcd80c7c545eb65b903"),
    "Qt/GPL-2.0-only.txt": (QT+"GPL-2.0-only.txt", "8177f97513213526df2cf6184d8ff986c675afb514d4e68a404010521b880643"),
    "models/RapidOCR/LICENSE": ("RapidAI/RapidOCR/main/LICENSE", "3e0af25fdd06aa9586ae97adb00ea927ebe5a3805ac77d2d3a81ce5f55693333"),
    "models/RapidOCR/MODEL_LICENSES.md": ("RapidAI/RapidOCR/main/python/MODEL_LICENSES.md", "7eb62bd5765467f8b6f1b610054b414c0e21cb9e32b1b70fb487b13363e6798a"),
    "models/RapidOCR/default_models.yaml": ("RapidAI/RapidOCR/main/python/rapidocr/default_models.yaml", "90e0159dead16c21adbf000014a46043c981ae097f041d92d8b19a52c2f2ed9a"),
    "models/PaddleOCR/LICENSE": ("PaddlePaddle/PaddleOCR/main/LICENSE", "3840c5c0c61c294264d2dd77b8777be6ddd90121ef4e0e64abcd22edea581d6e"),
    "models/U-2-Net/LICENSE": ("xuebinqin/U-2-Net/master/LICENSE", "c71d239df91726fc519c6eb72d318ec65820627232b2f796219e87dcf35d0ab4"),
    "models/rembg/LICENSE.txt": ("danielgatis/rembg/main/LICENSE.txt", "90a3215072968fd304669c5389f04f1274a587abdd0507d99dead0f5511f8999"),
}
NUGET = "https://api.nuget.org/v3-flatcontainer/microsoft.ai.directml/1.15.4/microsoft.ai.directml.1.15.4.nupkg"
# These byte ranges select only the three text files in the 202,292,617-byte NuGet archive.
DIRECTML = {
    "LICENSE-CODE.txt": (51634112, 638, "903df5512f7d02609fed0c780a9b704f5a3eeb6e4d84ebe42a29845c81899a3c"),
    "ThirdPartyNotices.txt": (51634796, 1703, "2c95795c13ff48a58b6ed916f37901c23d964b5d9d601af422f17ad2172e7950"),
    "LICENSE.txt": (105183221, 4246, "a05138e3a085ff60a44881eedfa58dccb03ecc1d7b1f6ae888418e8c2fec4b8d"),
}
MODELS = {
    "ch_PP-OCRv4_det_infer.onnx": "d2a7720d45a54257208b1e13e36a8479894cb74155a5efe29462512d42f49da9",
    "ch_PP-OCRv4_rec_infer.onnx": "48fc40f24f6d2a207a2b1091d3437eb3cc3eb6b676dc3ef9c37384005483683b",
    "u2netp.onnx": "309c8469258dda742793dce0ebea8e6dd393174f89934733ecc8b14c76f4ddd8",
}


def digest(data):
    return hashlib.sha256(data).hexdigest()


def put(folder, relative, data):
    target = (folder / relative).resolve()
    if not target.is_relative_to(folder) or not data:
        raise ValueError(f"Invalid or empty record: {relative}")
    if target.is_file() and target.read_bytes() == data:
        return
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("xb") as file:
        file.write(data)


def download(url, filename):
    if url != NUGET:
        with urlopen(url, timeout=20) as response:
            return response.read(200000)
    name = Path(filename).name
    pos, length, _ = DIRECTML[name]
    req = Request(url, headers={"Range": f"bytes={pos}-{pos+length+256}"})
    with urlopen(req, timeout=20) as response:
        if response.status != 206:
            raise ValueError("NuGet server did not support byte ranges")
        data = response.read(length + 257)
    n, extra = struct.unpack_from("<HH", data, 26)
    if data[:4] != b"PK\x03\x04" or data[30:30+n].decode() != name:
        raise ValueError("NuGet package layout changed")
    start = 30 + n + extra
    return zlib.decompress(data[start:start+length], -15)


def upstream(folder, allow_fetch):
    records = {}
    sources = {k: (GITHUB + path, sha) for k, (path, sha) in DECLARATIONS.items()}
    sources.update({f"DirectML/{k}": (NUGET, sha) for k, (_, _, sha) in DIRECTML.items()})
    for name, (url, sha) in sources.items():
        target = folder / name
        if target.exists():
            data = target.read_bytes()
        elif (ROOT / "licenses" / name).exists():
            data = (ROOT / "licenses" / name).read_bytes()
        elif allow_fetch:
            data = download(url, name)
        else:
            raise FileNotFoundError(f"Missing {name}. Use --fetch to retrieve published notices.")
        if digest(data) != sha:
            raise ValueError(f"Unexpected notice contents for {name}. Review upstream changes first.")
        put(folder, name, data)
        records[name] = {"url": url, "sha256": sha}
    return records


def package_files(folder, site):
    result = {}
    for dist in distributions(path=[str(site)]):
        metadata = dist.metadata
        name = re.sub("[-_.]+", "-", metadata["Name"].lower())
        docs = []
        for member in dist.files or ():
            file = Path(member)
            if ".." in file.parts or file.is_absolute():
                continue
            if file.parts[0].endswith(".dist-info"):
                short = file.relative_to(file.parts[0])
                if short.parts[0] == "licenses":
                    short = short.relative_to("licenses")
                elif not re.match(r"LICENSE|COPYING|NOTICE|AUTHORS", short.name, re.I):
                    continue
            elif name == "imagecodecs" and member.as_posix().startswith("imagecodecs/licenses/"):
                if not member.locate().stat().st_size:
                    continue
                short = Path(file.name)
            elif member.as_posix() in ("onnxruntime/LICENSE", "onnxruntime/ThirdPartyNotices.txt"):
                short = Path(file.name)
            else:
                continue
            file_path = member.locate().resolve()
            if not file_path.is_relative_to(site):
                raise ValueError(f"Manifest references an external file: {file}")
            data = file_path.read_bytes()
            dest = f"packages/{name}/{short.as_posix()}"
            put(folder, dest, data)
            docs.append(dest)
        if not docs:
            raise ValueError(f"Review missing license for {name}")
        license_name = (metadata.get("License-Expression") or metadata.get("License") or "见随包文本")
        role = "运行库" if name in RUNTIME else "构建工具" if name in BUILD else "环境依赖"
        result[name] = {
            "version": dist.version, "role": role,
            "metadata_license": " ".join(license_name.split()), "files": sorted(docs),
            "project": f"https://pypi.org/project/{name}/{dist.version}/",
        }
    if RUNTIME - result.keys():
        raise ValueError(f"Missing runtime packages: {sorted(RUNTIME - result.keys())}")
    if result["pyside6-essentials"]["version"] != "6.12.1":
        raise ValueError("Update Qt license record versions first")
    return dict(sorted(result.items()))


def model_files(folder):
    hashes = {}
    registry = (folder / "models/RapidOCR/default_models.yaml").read_text(encoding="utf8")
    source = ROOT.parent / "out/LumaView-REA/ocr-source/rapidocr_onnxruntime/models"
    for path in (ROOT / "models").glob("*.onnx"):
        sha = digest(path.read_bytes())
        if sha != MODELS.get(path.name):
            raise ValueError(f"Model changed, check the license and source of {path.name}")
        if path.name.startswith("ch_"):
            if f"SHA256: {sha}" not in registry:
                raise ValueError(f"OCR model missing from upstream registry: {path.name}")
            if source.exists() and digest((source / path.name).read_bytes()) != sha:
                raise ValueError(f"OCR wheel mismatch: {path.name}")
        hashes[path.name] = sha
    if hashes != MODELS:
        raise ValueError("Missing model files")
    return dict(sorted(hashes.items()))


def build(folder, allow_fetch):
    folder = folder.resolve()
    site = (Path(sys.prefix) / "Lib/site-packages").resolve()
    if not site.is_dir() or sys.prefix == sys.base_prefix:
        raise ValueError("Run from the 千千看图 Windows build venv")
    dml = digest((site / "onnxruntime/capi/DirectML.dll").read_bytes())
    if dml != "b73972115320e906a49602f2027a3266622881b0d325ba685e0f165a9482a8d7":
        raise ValueError("DirectML binary changed. Check the matching NuGet terms first.")
    python = platform.python_version()
    put(folder, "Python/LICENSE.txt", (Path(sys.base_prefix) / "LICENSE.txt").read_bytes())
    packages = package_files(folder, site)
    sources = upstream(folder, allow_fetch)
    models = model_files(folder)
    report = {"python": python, "packages": packages, "models_sha256": models,
              "directml_dll_sha256": dml, "notices": sources}
    put(folder, "manifest.json", (json.dumps(report, indent=2, ensure_ascii=False)+"\n").encode())
    rows = [f"| [{name}]({d['project']}) | {d['version']} | {d['role']} | "
            f"{d['metadata_license']} | [{len(d['files'])} 份](packages/{name}/) |" for name, d in packages.items()]
    text = f"""# 千千看图 第三方组件与模型来源

此目录包含 Python {python} 的[许可](Python/LICENSE.txt)、构建环境中各软件包的许可及部分上游补充材料。[清单](manifest.json)列出了文件名、来源链接和外部材料的 SHA-256。包名对应构建环境，构建工具和环境依赖可能不会随应用加载。表中许可取自包元数据，二进制依赖另有条款。

| 包名 | 版本 | 用途 | 元数据声明 | 许可文件 |
| --- | --- | --- | --- | --- |
{chr(10).join(rows)}

## 需要单独核对的组件

- Qt、PySide6、Shiboken 以动态库形式使用。包元数据列出开源许可选项，随包商业许可说明不代表持有商业授权。[Qt 许可文本](Qt/)来自 6.12.1 源码树。[Qt 源码](https://download.qt.io/archive/qt/6.12/6.12.1/)及 [Qt for Python 的第三方声明](https://doc.qt.io/qtforpython-6/licenses.html)可供核查。尚未逐一审计每个插件和底层库。
- pillow-heif 的[二进制轮包说明](packages/pillow-heif/LICENSES_bundled.txt)标明 GPLv2，包含 x265 等组件。源代码的 BSD-3-Clause 标签不涵盖整套二进制依赖。
- rawpy 随附 [LibRaw 许可](packages/rawpy/LICENSE.LibRaw)。pypdfium2 随附 [PDFium 与其他依赖声明](packages/pypdfium2/BUILD_LICENSES/)。
- ONNX Runtime 的 [MIT 声明](packages/onnxruntime-directml/LICENSE)与[第三方说明](packages/onnxruntime-directml/ThirdPartyNotices.txt)来自已装包。另附 [Microsoft.AI.DirectML 1.15.4](https://www.nuget.org/packages/Microsoft.AI.DirectML/1.15.4) 的[许可](DirectML/LICENSE.txt)及[第三方说明](DirectML/ThirdPartyNotices.txt)。安装包中的 DirectML.dll 文件版本为 1.15.4，与同版本 NuGet x64 DLL 的 SHA-256 不同，两者未按字节认定为同一个文件。

## 本地模型

- 两个中文 PP-OCRv4 模型取自 [rapidocr-onnxruntime 1.4.4](https://pypi.org/project/rapidocr-onnxruntime/1.4.4/) 的 wheel。检测与识别权重均与 [RapidOCR 模型表](models/RapidOCR/default_models.yaml)中对应的 mobile 记录按 SHA-256 匹配。见 [RapidOCR 模型归属说明](models/RapidOCR/MODEL_LICENSES.md)、[RapidOCR 许可](models/RapidOCR/LICENSE)及 [PaddleOCR 许可](models/PaddleOCR/LICENSE)。上游将注册模型标为 Apache-2.0。
- 抠图模型来自 [rembg 的 u2netp.onnx](https://github.com/danielgatis/rembg/releases/download/v0.0.0/u2netp.onnx)。研究项目为 Qin 等人的 [U²-Net](https://github.com/xuebinqin/U-2-Net)。附上[原仓库许可](models/U-2-Net/LICENSE)和[转换工具仓库许可](models/rembg/LICENSE.txt)以供核对。[rembg 的模型说明](https://github.com/danielgatis/rembg#models)区分了程序和权重的许可。本次未核实该 ONNX 文件的独立授权范围。

## 覆盖范围

本清单用于追溯本机构建的依赖，未完成对外再分发审核。对外提供软件前应核对模型、第三方库、编解码器和运行时组件的许可、署名及源码提供条件。
"""
    put(folder, "README.md", text.encode())
    count = sum(len(p["files"]) for p in packages.values())
    print(f"OK: {len(packages)} distributions, {count} bundled notices, "
          f"{len(sources)} upstream records, {len(models)} model identities")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT/"licenses")
    parser.add_argument("--fetch", action="store_true")
    args = parser.parse_args()
    build(args.output, args.fetch)

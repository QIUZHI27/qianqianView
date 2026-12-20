"""Build the current-user Windows installer from a fresh PyInstaller distribution."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import tempfile
from zipfile import ZipFile

HERE = Path(__file__).resolve().parent
NSIS_SHA256 = "ba63dffc4410ee89193e1cb5a41989991bd77c61068da17e3156d136b7b0b3d8"
APP = "千千看图"
VERSION = "1.4"
ICON_PNG = Path("_internal") / (APP + ".png")
REQUIRED = {
    Path(APP + ".exe"),
    Path(APP + ".scr"),
    ICON_PNG,
    Path("_internal/PySide6/Qt6Widgets.dll"),
    Path("_internal/base_library.zip"),
    Path("_internal/使用说明.md"),
    Path("_internal/thumbs/千千看图缩略图.dll"),
    Path("_internal/thumbs/千千看图缩略图检测.exe"),
    Path("_internal/models/ch_PP-OCRv4_det_infer.onnx"),
    Path("_internal/models/ch_PP-OCRv4_rec_infer.onnx"),
    Path("_internal/models/u2netp.onnx"),
}


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def payload(root):
    if not root.is_dir() or root.name != APP:
        raise ValueError("请选择构建出的“千千看图”文件夹。")
    files = []
    for folder, dirs, names in os.walk(root, onerror=raise_error):
        for item in [Path(folder)] + [Path(folder, n) for n in dirs + names]:
            if item.lstat().st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                raise ValueError(f"不能打包链接或重解析点 {item}")
        for filename in names:
            path = (Path(folder) / filename).relative_to(root)
            if (path.parts[0] != "_internal" and path not in REQUIRED
                    and path != Path("release.json")):
                raise ValueError(f"意外的顶层文件 {path}")
            if ('$' in str(path) or '"' in str(path) or ".." in path.parts
                    or path.suffix.lower() in {".py", ".log", ".ps1", ".bat", ".cmd"}
                    or (path.suffix.lower() in {".zip", ".exe", ".scr"} and path not in REQUIRED)
                    or any(x.startswith("2345") for x in path.parts)):
                raise ValueError(f"意外的文件名 {path}")
            files.append(path)
    if missing := REQUIRED.difference(files):
        raise ValueError(f"缺少运行文件 {missing}")
    exe = root / (APP + ".exe")
    with exe.open("rb") as stream:
        if stream.read(2) != b"MZ":
            raise ValueError("EXE 文件头无效。")
        stream.seek(60)
        stream.seek(int.from_bytes(stream.read(4), "little"))
        if stream.read(6) != b"PE\x00\x00\x64\x86":
            raise ValueError("主程序不是 x64 Windows 文件。")
    return sorted(files)


def raise_error(error):
    raise error


def stage(root, work, files):
    # Freeze the inputs before hashing and generating the matching removal list.
    snapshot = work / "payload"
    content = {}
    for file in files:
        dest = snapshot / file
        dest.parent.mkdir(exist_ok=True, parents=True)
        shutil.copyfile(root / file, dest)
        content[file.as_posix()] = digest(dest)
    if content[APP + ".exe"] != content[APP + ".scr"]:
        raise ValueError("屏保和主程序的内容不匹配。")
    if "release.json" in content:
        doc = json.loads((snapshot / "release.json").read_text("utf-8-sig"))
        expected = {f"{APP}/{k}": v for k, v in content.items() if k != "release.json"}
        if (doc["product"], doc["version"], doc["sha256"]) != (APP, VERSION, expected):
            raise ValueError("发行清单与待打包文件不一致。")
    identity = hashlib.sha256(json.dumps(content, sort_keys=True).encode()).hexdigest()
    kib = sum((snapshot / p).stat().st_size + 1023 for p in files) // 1024
    limit = 248 - max(len(str(p).encode("utf-16-le")) // 2 for p in files) - 1
    if limit < 64:
        raise ValueError("包内路径过长。")
    lines = [
        f'!define PACKAGE_ID "{identity}"',
        f'!define VERSION "{VERSION}"',
        f'!define SIZE_KIB {kib}',
        f'!define DIR_LIMIT {limit}',
        "!macro InstallFiles",
    ]
    dirs = sorted({p for f in files for p in f.parents}, key=lambda p: (len(p.parts), p))
    for path in dirs:
        relative = "" if not path.parts else "\\" + str(path)
        lines.extend([f'  SetOutPath "$INSTDIR{relative}"', "  IfErrors failed"])
        for file in files:
            if file.parent == path:
                lines.extend([f'  File "payload\\{file}"', "  IfErrors failed"])
    lines.extend(["!macroend", "!macro CheckFolders"])
    for path in dirs:
        relative = "" if not path.parts else "\\" + str(path)
        lines.extend([f'  StrCpy $0 "$INSTDIR{relative}"', "  Call un.CheckFolder"])
    lines.extend(["!macroend", "!macro CheckFiles"])
    for path in files:
        lines.extend([f'  StrCpy $0 "$INSTDIR\\{path}"', "  Call un.CheckFile"])
    lines.extend(["!macroend", "!macro RemoveFiles"])
    for path in files:
        lines.append(f'  Delete "$INSTDIR\\{path}"')
    lines.extend(["!macroend", "!macro RemoveFolders"])
    for path in reversed(dirs):
        relative = "" if not path.parts else "\\" + str(path)
        lines.append(f'  RMDir "$INSTDIR{relative}"')
    lines.append("!macroend")
    (work / "payload.nsh").write_text("\n".join(lines) + "\n", encoding="utf-8-sig")
    print(f"共 {len(files)} 个文件，安装路径上限 {limit} 个 UTF-16 单元，包标识 {identity}", flush=True)


def wizard_panel(work):
    """Render the application's own logo on the NSIS welcome and finish pages."""
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QColor, QImage, QPainter

    logo = QImage(str(work / "payload" / ICON_PNG))
    if logo.isNull():
        raise ValueError("无法读取千千看图的应用图标。")
    # The native wizard expects an opaque 164:314 panel. Render at double size.
    panel = QImage(328, 628, QImage.Format.Format_RGB32)
    panel.fill(QColor("#f1f7ff"))
    logo = logo.scaled(208, 208, Qt.KeepAspectRatio, Qt.SmoothTransformation)
    with QPainter(panel) as painter:
        painter.drawImage((panel.width() - logo.width()) // 2, 110, logo)
    if not panel.save(str(work / "wizard.bmp"), "BMP"):
        raise OSError("无法写入千千看图安装向导侧栏。")


def build(root, archive, output, sign_thumbprint=None):
    signing = []
    if sign_thumbprint is not None:
        if not re.fullmatch(r"[0-9A-Fa-f]{40}", sign_thumbprint):
            raise ValueError("代码签名证书指纹必须为 40 位十六进制数。")
        if not shutil.which("signtool.exe"):
            raise ValueError("请将 Windows SDK 的 signtool.exe 目录加入 PATH。")
        signing = ["/DSIGN_THUMBPRINT=" + sign_thumbprint.upper()]
    if output.name.lower() == "setup.exe":
        raise ValueError("请使用包含产品名的安装文件名，避开通用 setup.exe 兼容性规则。")
    if output.exists() or output.suffix.lower() != ".exe":
        raise ValueError("请指定一个尚不存在的 .exe 输出文件。")
    if output.is_relative_to(root):
        raise ValueError("请将安装包存放在待打包目录之外。")
    if digest(archive) != NSIS_SHA256:
        raise ValueError("NSIS 3.13 ZIP 的 SHA-256 校验失败。")
    files = payload(root)
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output.parent) as temp:
        work = Path(temp)
        stage(root, work, files)
        wizard_panel(work)
        shutil.copyfile(HERE / "setup.nsi", work / "setup.nsi")
        shutil.copyfile(HERE.parent / (APP + ".ico"), work / "icon.ico")
        with ZipFile(archive) as source:
            source.extractall(work)
        compiler = work / "nsis-3.13" / "Bin" / "makensis.exe"
        subprocess.run(
            [str(compiler), "/NOCONFIG", "/INPUTCHARSET", "UTF8",
             "/OUTPUTCHARSET", "UTF8", "/V3", "/WX", *signing, "setup.nsi"],
            cwd=work,
            env={**os.environ, "NSISDIR": str(compiler.parent.parent)},
            check=True,
        )
        with (work / "千千看图安装包.exe").open("rb") as src, output.open("xb") as dest:
            shutil.copyfileobj(src, dest)
    print(f"{digest(output)}  {output}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="构建千千看图的当前用户安装包")
    parser.add_argument("root", type=Path, help="含千千看图.exe 的构建目录")
    parser.add_argument("archive", type=Path, help="已下载的原版 nsis-3.13.zip")
    parser.add_argument("output", type=Path, help="新的安装 EXE 路径")
    parser.add_argument("--sign-thumbprint", help="用于签署安装和卸载程序的当前用户代码签名证书指纹")
    args = parser.parse_args()
    build(args.root.absolute(), args.archive.resolve(), args.output.resolve(), args.sign_thumbprint)


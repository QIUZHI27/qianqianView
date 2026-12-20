# -*- mode: python ; coding: utf-8 -*-
from PyInstaller.utils.hooks import collect_dynamic_libs, collect_data_files
from PyInstaller.utils.win32 import versioninfo as vi

version = vi.VSVersionInfo(
    ffi=vi.FixedFileInfo(filevers=(1, 3, 0, 0), prodvers=(1, 3, 0, 0)),
    kids=[
        vi.StringFileInfo([
            vi.StringTable("080404B0", [
                vi.StringStruct("CompanyName", "千千看图"),
                vi.StringStruct("FileDescription", "千千看图"),
                vi.StringStruct("FileVersion", "1.3.0.0"),
                vi.StringStruct("InternalName", "千千看图"),
                vi.StringStruct("OriginalFilename", "千千看图.exe"),
                vi.StringStruct("ProductName", "千千看图"),
                vi.StringStruct("ProductVersion", "1.3"),
            ])
        ]),
        vi.VarFileInfo([vi.VarStruct("Translation", [0x0804, 1200])]),
    ],
)

binaries = sum([collect_dynamic_libs(p) for p in ("rawpy","onnxruntime","pypdfium2_raw")], [])
binaries.extend([("thumbs/千千看图缩略图.dll","thumbs"),("thumbs/千千看图缩略图检测.exe","thumbs")])
data = [("models/*.onnx","models"),("licenses","licenses"),("使用说明.md","."),("千千看图.png",".")]
for package in ("pypdfium2_raw","pypdfium2"):
    data.extend(collect_data_files(package,includes=["*.json"]))
a = Analysis(["main.py"],pathex=[],binaries=binaries,datas=data,
             hiddenimports=["PIL.AvifImagePlugin","PIL.Jpeg2KImagePlugin","PySide6.QtPrintSupport"]
                 + ["imagecodecs._" + k for k in ("shared","shared_cython","jpegxr","jpegxl","jpegls","exr","rgbe")],
             excludes=["tkinter","matplotlib","scipy","torch","IPython","pytest","PySide6.QtWebEngineCore"],
             noarchive=False)
pyz=PYZ(a.pure)
exe=EXE(pyz,a.scripts,[],exclude_binaries=True,name="千千看图",debug=False,
        strip=False,upx=False,console=False,icon="千千看图.ico",version=version)
coll=COLLECT(exe,a.binaries,a.datas,strip=False,upx=False,name="千千看图")
from pathlib import Path
from shutil import copyfile
out = Path(DISTPATH) / "千千看图"
copyfile(out / "千千看图.exe", out / "千千看图.scr")


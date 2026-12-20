# 千千看图 1.3

<img src="千千看图.png" alt="千千看图" width="88" align="right">

千千看图是一款 Windows x64 桌面看图工具。可以按文件夹浏览图片、播放动图和幻灯片、编辑照片、批量改名或转换格式，也可以阅读 PDF 与 OFD。文字识别和智能抠图使用随包提供的本地模型。

**[下载安装版或便携版](https://github.com/QIUZHI27/qianqianView/releases/tag/v1.3)** · [使用说明](使用说明.md) · [功能与限制](功能核对.md)

在发布页的 Assets 中选择安装包 EXE，或将便携版 ZIP 完整解压后运行“千千看图.exe”。两个文件均未做数字签名。发布页列有各自的 SHA-256。

| 操作 | 快捷键 |
| --- | --- |
| 调整图片尺寸并对照预览 | Ctrl+E |
| 批量转换、添加水印 | Ctrl+M |
| 批量改名 | Ctrl+N |
| 在文档阅读器中选页提取文字 | Ctrl+Shift+T |
| 开始放映 | F5 |

安装版和便携版共用当前用户设置。1.3 与 1.2.1 也会共用设置。更换安装版前请先阅读[安装与卸载说明](使用说明.md#安装与卸载)。

## 构建

在本机使用 Windows 11 x64、CPython 3.12.10、PyInstaller 6.22.3 构建。建议将源码解压到简短的可写路径。以下命令在源码根目录的 PowerShell 执行，创建新的虚拟环境并安装锁定依赖。

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install --only-binary=:all: -r requirements.txt
.\.venv\Scripts\python.exe -m unittest discover -v
.\.venv\Scripts\python.exe main.py
.\.venv\Scripts\python.exe -m PyInstaller 千千看图.spec
```

程序入口为 main.py。构建产物在 dist\千千看图。重新构建可以选择新的 --distpath，保留先前版本。仓库已带图标、三个模型、许可材料和说明文档。collect_licenses.py 用于收集构建环境的材料，运行和打包无需执行它。更换模型和依赖时，请同步核查许可与清单。

测试使用 Windows 字体和 DirectML 设备。相机缩略图测试 test_optional_camera_fixtures 使用两张仓库外的 RAW 样本，未提供这两张图时会跳过该项。

可在新的可写空目录内调用 千千看图.exe --self-test。进程退出码为 0 表示本轮检查通过，结果写入当前目录 千千看图-自检.json，文件存在时不会覆盖。需要 Windows、微软雅黑和可用的 DirectML 设备。自检以合成图片执行，不操作桌面、不更改系统默认应用。普通运行不触发自检。

源码包的 thumbs 目录包含已编译的 x64 文件，重新生成请参阅 [构建缩略图](thumbs/README.md)。千千看图.spec 会在运行目录生成同名 .scr。每次自检自动选择可用文件名，报告写入失败退出码为 2。未启用自检时不会自动更改系统关联或屏保。

1.3 的本地升级功能只识别带清单的 ZIP。普通构建后直接运行 EXE 即可。制作升级包时，以 千千看图/ 为唯一根目录，逐项对文件计算 SHA-256 小写十六进制摘要。新增 千千看图/release.json，写入 product 为 千千看图、version 为数字版本字符串、sha256 为“完整 ZIP 内路径到摘要”的对象，不包含清单自己。以正斜杠存储文件路径，不要创建空目录条目。升级只解压新版本，保留旧版。发行清单不能校验作者身份。

安装向导的生成方法与卸载范围见 [Windows x64 安装包](installer/README.md)。1.1 和 1.2 的资料可在旧版导出后手动导入。

## 代码结构

| 模块 | 作用 |
| --- | --- |
| main.py、widgets.py、dialogs.py | 主窗口、相册、翻页、播放、截图、格式转换与编辑协调 |
| images.py、vision.py | 解码、多帧、元数据、安全写入、本机识字与抠图 |
| editor.py、batch.py | 图片编辑、重命名、批量输出与打印 |
| pdfdesk.py、pdfnotes.py、ofd.py | 多标签、批注、Word 与 OFD 静态呈现 |
| design.py、design_model.py、frames.py | 设计工程和动画编辑 |
| formats.py、localdata.py | 扩展解码、ICC、资料迁移、本地版本包校验 |
| integration.py、thumbs_win.py、thumbs/、saver.py | 可选的关联与撤销、缩略图 DLL、测试客户端及屏保 |
| test_*.py、selftest.py | 模块、界面与打包自检 |

## 方案选择

本机已有 Python、Pillow 和 PDFium 工具，未在当前项目中找到可直接复用的桌面看图应用。采用隔离环境、Qt 6 Widgets 和公开编解码组件，便于把阅读、编辑、批量操作和 DirectML 推理放在同一程序中。未移植原软件代码。主要候选和选择依据如下。

| 候选 | 取舍 |
| --- | --- |
| [nomacs](https://github.com/nomacs/nomacs) | C++/Qt 6，GPLv3，支持相机 RAW 与 PSD。Windows 源码构建、子模块和可选插件的接入成本较高。此次用 [Pillow](https://github.com/python-pillow/Pillow) 和 LibRaw 提供图片编解码，选择 PySide6 负责交互。 |
| [Converseen](https://github.com/Faster3ck/Converseen)、[OncePower](https://gitee.com/ilgnefz/once_power) | 分别为独立的批处理、改名应用。此次直接复用本程序的解码、预览和冲突保护，避免额外启动另一套应用。 |
| [pypdfium2](https://github.com/pypdfium2-team/pypdfium2)、[pypdf](https://github.com/py-pdf/pypdf) | 采用二者做 PDF 渲染与结构操作。阅读器无需浏览器组件。Word 导出采用标准 OOXML，功能偏重文字提取。 |
| [OFDRW](https://gitee.com/ofdrw/ofdrw)、[easyofd](https://github.com/renoyuan/easyofd) | 前者涉及 Java，后者涉及额外 PDF 组件。使用 Qt 和标准库处理常见 OFD 静态绘制，保真范围有限。 |
| [RapidOCR](https://github.com/RapidAI/RapidOCR)、[rembg](https://github.com/danielgatis/rembg) | 使用 PP-OCRv4 检测和识别模型、U²-Net 小模型。本地调用 ONNX Runtime DirectML，实际推理节点记录见验收文件。只保留所需模型，不在运行时下载。 |
| [imagecodecs](https://github.com/cgohlke/imagecodecs)、[Wand](https://github.com/emcconville/wand)、[imageio](https://github.com/imageio/imageio) | 选用有 CPython 3.12 Windows 轮子的 imagecodecs，仅打包五类目标解码器和共享模块，沿用 NumPy。Wand 还需 ImageMagick，imageio 依赖后端插件。 |
| [Arcade 屏保框架](https://github.com/SirGnip/arcade_screensaver_framework)、[CrystalPhotoScreenSaver](https://github.com/Sapphica/CrystalPhotoScreenSaver) | 为避免额外图形框架，按 [Windows 屏保示例](https://learn.microsoft.com/en-us/previous-versions/windows/desktop/ms686421%28v%3Dvs.85%29) 用现有 Qt 窗口实现参数处理、预览和显示。 |
| [Windows 原生缩略图示例](https://learn.microsoft.com/en-us/samples/microsoft/windows-classic-samples/recipethumbnailprovider/)、[PowerToys](https://github.com/microsoft/PowerToys) | 采用自有原生接口并复用 LibRaw 和 PDFium。未引入完整文件管理器套件。 |
| [YFT Design](https://gitee.com/dromara/yft-design)、[CuteCanvas](https://github.com/Artificial-Sweetener/CuteCanvas) | 复用现有 Qt 和 Pillow 写画布，便于与查看、编辑窗口共享图片。没有复制第三方模板。 |

## 第三方组件与模型

各依赖版本和第三方声明见[材料清单](licenses/README.md)。安装目录和便携目录下的 `_internal/licenses` 中也包含相关文本。

- **Qt、PySide6 和 Shiboken** 以动态库形式使用，见 [LGPLv3 等许可文本](licenses/Qt/)、[Qt 6.12.1 源码](https://download.qt.io/official_releases/qt/6.12/6.12.1/submodules/)及 [PySide6 和 Shiboken 6.12.1 源码](https://download.qt.io/official_releases/QtForPython/pyside6/PySide6-6.12.1-src/)。可在关闭程序后，在便携版副本的 `_internal/PySide6` 和 `_internal/shiboken6` 中替换为二进制接口兼容的库。
- **HEIF 编解码** 使用 [pillow-heif 1.9.0](https://pypi.org/project/pillow-heif/1.9.0/)。上游将包含 x265 的二进制包标为 GPLv2。libheif、libde265、x265 及其源码链接见[上游声明](licenses/packages/pillow-heif/LICENSES_bundled.txt)。
- **文字识别** 使用 [PaddleOCR](https://github.com/PaddlePaddle/PaddleOCR) 的 PP-OCRv4 模型，见 [RapidOCR 模型说明](licenses/models/RapidOCR/MODEL_LICENSES.md)。
- **智能抠图** 使用 Qin 等人的 [U²-Net](https://github.com/xuebinqin/U-2-Net)，ONNX 文件取自 [rembg](https://github.com/danielgatis/rembg/releases/tag/v0.0.0)。[原作者的许可说明](https://github.com/xuebinqin/U-2-Net/issues/208)涵盖其仓库发布的模型，另提醒核对训练数据条款。此处 ONNX 转换文件的独立授权范围尚未核实。

第三方组件和模型的再分发审查尚未完成。本仓库未另行指定项目级许可证。


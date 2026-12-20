# 千千看图 第三方组件与模型来源

此目录包含 Python 3.12.10 的[许可](Python/LICENSE.txt)、构建环境中各软件包的许可及部分上游补充材料。[清单](manifest.json)列出了文件名、来源链接和外部材料的 SHA-256。包名对应构建环境，构建工具和环境依赖可能不会随应用加载。表中许可取自包元数据，二进制依赖另有条款。

| 包名 | 版本 | 用途 | 元数据声明 | 许可文件 |
| --- | --- | --- | --- | --- |
| [altgraph](https://pypi.org/project/altgraph/0.17.5/) | 0.17.5 | 构建工具 | MIT | [1 份](packages/altgraph/) |
| [flatbuffers](https://pypi.org/project/flatbuffers/26.12.11/) | 26.12.11 | 环境依赖 | Apache 2.0 | [1 份](packages/flatbuffers/) |
| [imagecodecs](https://pypi.org/project/imagecodecs/2026.11.11/) | 2026.11.11 | 扩展图片解码 | BSD-3-Clause | [66 份，含上游组件](packages/imagecodecs/) |
| [mpmath](https://pypi.org/project/mpmath/1.3.0/) | 1.3.0 | 环境依赖 | BSD | [1 份](packages/mpmath/) |
| [numpy](https://pypi.org/project/numpy/2.5.5/) | 2.5.5 | 运行库 | BSD-3-Clause AND 0BSD AND MIT AND Zlib AND CC0-1.0 | [17 份](packages/numpy/) |
| [onnxruntime-directml](https://pypi.org/project/onnxruntime-directml/1.24.4/) | 1.24.4 | 运行库 | MIT License | [2 份](packages/onnxruntime-directml/) |
| [packaging](https://pypi.org/project/packaging/26.4/) | 26.4 | 环境依赖 | Apache-2.0 OR BSD-2-Clause | [3 份](packages/packaging/) |
| [pefile](https://pypi.org/project/pefile/2024.8.26/) | 2024.8.26 | 构建工具 | MIT | [1 份](packages/pefile/) |
| [pillow](https://pypi.org/project/pillow/13.0.0/) | 13.0.0 | 运行库 | MIT-CMU | [1 份](packages/pillow/) |
| [pillow-heif](https://pypi.org/project/pillow-heif/1.9.0/) | 1.9.0 | 运行库 | BSD-3-Clause | [2 份](packages/pillow-heif/) |
| [protobuf](https://pypi.org/project/protobuf/7.37.1/) | 7.37.1 | 环境依赖 | BSD-3-Clause | [1 份](packages/protobuf/) |
| [pyinstaller](https://pypi.org/project/pyinstaller/6.22.3/) | 6.22.3 | 构建工具 | GPLv2-or-later with a special exception which allows to use PyInstaller to build and distribute non-free programs (including commercial ones) | [1 份](packages/pyinstaller/) |
| [pyinstaller-hooks-contrib](https://pypi.org/project/pyinstaller-hooks-contrib/2026.11/) | 2026.11 | 构建工具 | 见随包文本 | [1 份](packages/pyinstaller-hooks-contrib/) |
| [pypdf](https://pypi.org/project/pypdf/7.4.2/) | 7.4.2 | 运行库 | BSD-3-Clause | [1 份](packages/pypdf/) |
| [pypdfium2](https://pypi.org/project/pypdfium2/5.15.2/) | 5.15.2 | 运行库 | BSD-3-Clause, Apache-2.0, dependency licenses | [37 份](packages/pypdfium2/) |
| [pyside6-essentials](https://pypi.org/project/pyside6-essentials/6.12.1/) | 6.12.1 | 运行库 | LGPL-3.0-only OR GPL-2.0-only OR GPL-3.0-only | [1 份](packages/pyside6-essentials/) |
| [pywin32-ctypes](https://pypi.org/project/pywin32-ctypes/0.2.3/) | 0.2.3 | 构建工具 | BSD-3-Clause | [1 份](packages/pywin32-ctypes/) |
| [rawpy](https://pypi.org/project/rawpy/0.28.0/) | 0.28.0 | 运行库 | MIT | [2 份](packages/rawpy/) |
| [send2trash](https://pypi.org/project/send2trash/2.2.0/) | 2.2.0 | 运行库 | BSD-3-Clause | [1 份](packages/send2trash/) |
| [setuptools](https://pypi.org/project/setuptools/84.2.1/) | 84.2.1 | 构建工具 | MIT | [1 份](packages/setuptools/) |
| [shiboken6](https://pypi.org/project/shiboken6/6.12.1/) | 6.12.1 | 运行库 | LGPL-3.0-only OR GPL-2.0-only OR GPL-3.0-only | [1 份](packages/shiboken6/) |
| [sympy](https://pypi.org/project/sympy/1.14.0/) | 1.14.0 | 环境依赖 | BSD | [2 份](packages/sympy/) |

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

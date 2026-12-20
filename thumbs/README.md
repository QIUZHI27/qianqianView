# 千千看图 64 位缩略图组件

千千看图缩略图.dll 提供 IClassFactory、IInitializeWithStream、IThumbnailProvider。保留 Windows 默认的进程隔离，通过数据流读取内容。组件不注册自身，不调用 Python，不向外发送数据，不写图片目录。必要时根据 DLL 自身位置加载相邻的 rawpy/raw_r.dll 或 pypdfium2_raw/pdfium.dll。

千千看图缩略图检测.exe 仅用于手动测试与自动验收。直接加载同目录 DLL，不通过注册表激活。它接收图片路径与最大边长，标准输出为二进制 LV32、两个小端 32 位宽高值，以及自上而下的预乘 BGRA 像素。主程序使用 15 秒超时，预览时不会开启或修改系统关联。

## 构建与测试

在源码根目录中运行下列命令。已有可用的 Zig 0.14.1 时，可略过下载并向 build.ps1 传入 -Zig 参数和编译器的完整路径。构建脚本通过 brand.rc 嵌入中文版本信息和源码根目录的千千看图.ico。更换图标时请重新生成两个文件。

~~~powershell
uv pip install --no-cache --no-config --python .venv/Scripts/python.exe --no-deps --target thumbs/.tool ziglang==0.14.1
pwsh -NoProfile -File thumbs/build.ps1
.venv/Scripts/python.exe -m unittest -v test_thumbs_win
~~~

构建采用 [Zig 官方 PyPI 发行版](https://github.com/ziglang/zig-pypi)提供的 C++ 编译器及 Windows 头文件。运行版仅需将千千看图缩略图.dll 和千千看图缩略图检测.exe 放在 PyInstaller 的 _internal/thumbs 目录，同时保留 _internal/rawpy 与 _internal/pypdfium2_raw。不要打包 .tool、.cache 或 .lib 文件。测试使用临时目录复制运行文件并通过模拟存储检查登记，不改本机注册表。

## 使用范围

在打包版的缩略图设置中按需选择格式，点击启用或修复并确认。撤销仅作用于原位置的登记。已有第三方处理器会被保留。移动应用前请先撤销。若资源管理器使用旧缓存，先检查系统是否允许显示缩略图，再尝试刷新文件夹或使用一张新图验证。

输入上限 256 MiB，输出最长边不超过 2048 像素。优先使用 PSD/PSB 内嵌 JPEG，其次解析合并图的原始像素或 PackBits 行。RAW 只使用可读取的内嵌预览。PDF 与兼容 AI 只渲染首页。TIFF、WebP 和其他可识别的图片流依赖 WIC。未实现 PSD 分层重新合成、ZIP 编码的合并数据、专有 AI 对象或所有相机机型的兼容。

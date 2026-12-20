# 千千看图 1.3 安装包

安装向导只为当前用户安装，默认使用 `%LOCALAPPDATA%\Programs\qianqianView`。可以选择尚未创建的其他本地文件夹，支持中文和空格。安装程序会尝试在当前用户的开始菜单和桌面创建“千千看图”快捷方式，已有同名快捷方式会保留。安装程序不会变更默认应用、启用屏保或自动登记缩略图。

## 构建

在 Windows x64 上按源码根目录的说明生成 `dist\千千看图`，再下载 [NSIS 3.13 原版便携 ZIP](https://sourceforge.net/projects/nsis/files/NSIS%203/3.13/nsis-3.13.zip/download)。如果官方镜像只返回 HTML，可用 [原包镜像](https://github.com/egoist/mygo/releases/download/nsis-3.13/nsis-3.13.zip)。将 ZIP 原样保存到源码根目录旁边。脚本先核对与官方公布值一致的 SHA-256，再临时解压编译器。无需安装 NSIS。

```text
ba63dffc4410ee89193e1cb5a41989991bd77c61068da17e3156d136b7b0b3d8
```

以下命令在源码根目录用 PowerShell 执行。构建脚本使用项目已有的 Python 3.12 和 PySide6。安装器和卸载器共用源码根目录的 `千千看图.ico`。欢迎和完成页面的侧栏取自运行目录内的 `_internal\千千看图.png`，按原始宽高比显示。

```powershell
.\.venv\Scripts\python.exe -B -X utf8 .\installer\build.py '.\dist\千千看图' '..\nsis-3.13.zip' '..\千千看图-1.3-安装包.exe'
```

1. 第一个参数指向完整的程序目录。构建器检查 x64 主程序、同内容屏保、Qt、内置模型、缩略图组件和说明。若附有 `release.json`，还会逐项核对产品、版本、文件清单与 SHA-256。
2. 第二个参数为编译器原包。使用 [NSIS 官方按用户安装示例](https://github.com/nsis-dev/nsis/blob/master/Examples/install-per-user.nsi) 的当前用户模式。其 Unicode 引导程序启动 x64 载荷，安装前会检查本机处理器体系结构。使用 NSIS 的 zlib 压缩和标准插件，参见 [许可证](https://nsis.sourceforge.io/License)。也评估了 [WiX 3](https://github.com/wixtoolset/wix3/releases)，本项目需要单文件中文向导和逐项卸载，选择 NSIS 便携编译器，省去 MSI 组件映射及额外构建工具。
3. 第三个参数必须是程序目录外未占用的输出文件。请留出约 500 MiB 临时空间，建议使用较短的构建目录。构建完成会打印安装包 SHA-256。该流程没有代码签名步骤。

## 卸载和验证

若曾手动启用文件关联或缩略图，先在应用中撤销相应登记。若启用了屏保，先切换系统屏保。退出应用后，在 Windows“设置 → 应用 → 已安装的应用”中选择“千千看图”卸载。安装器为每个用户保留一份安装记录，发现已安装的 1.2 或当前版本时会提示先卸载。

卸载程序核对当前用户的安装路径和包标识，按打包时生成的路径清单移除文件，只清理空目录。个人设置和清单外的文件会保留。请勿用个人文件替换包内同名文件。遇到占用或残余文件时，先检查提示，保留个人文件，然后重新卸载或为新版本选择另一个新目录。

开发验证可在一次性 Windows x64 沙盒中运行安装包和 `卸载千千看图.exe`，两者均支持大写 `/S` 静默参数。按以下步骤记录结果。

- 对照安装目录中的所有文件与构建输入的 SHA-256，另有 `卸载千千看图.exe`。
- 确认开始菜单及桌面的快捷方式目标和图标均指向本次安装的 `千千看图.exe`。在 `HKCU\Software\Microsoft\Windows\CurrentVersion\Uninstall\千千看图` 检查名称、版本、安装路径与卸载指令。显示名称与发布者均应为“千千看图”。
- 关闭测试程序，往安装目录放一个新的 `keep.txt` 后卸载。等待卸载子进程结束，核对主程序、屏保、快捷方式和卸载记录已移除，`keep.txt` 仍在。


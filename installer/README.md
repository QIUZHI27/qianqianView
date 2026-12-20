# 千千看图 1.4 安装包

安装向导只为当前用户安装，默认使用 `%LOCALAPPDATA%\Programs\qianqianView`。可以选择尚未创建的其他本地文件夹，支持中文和空格。安装程序会尝试在当前用户的开始菜单和桌面创建“千千看图”快捷方式，已有同名快捷方式会保留。安装程序不会变更默认应用、启用屏保或自动登记缩略图。

已构建的[安装版](https://github.com/QIUZHI27/qianqianView/releases/download/v1.4/1.4-windows-x64-setup.exe)和[便携版](https://github.com/QIUZHI27/qianqianView/releases/download/v1.4/1.4-windows-x64-portable.zip)与 1.3、1.2.1 共用当前用户设置。1.4 发布包使用“千千看图”自签名证书。Windows 默认不信任该证书，可能提示“未知发布者”。仓库另附[公开证书](../signatures/v1.4/千千看图.cer)和[便携版 ZIP 分离签名](../signatures/v1.4/1.4-windows-x64-portable.zip.p7s)。自签名证书不能独立证明发布者身份。

## 构建

在 Windows x64 上按源码根目录的说明生成 `dist\千千看图`，再下载 [NSIS 3.13 原版便携 ZIP](https://sourceforge.net/projects/nsis/files/NSIS%203/3.13/nsis-3.13.zip/download)。如果官方镜像只返回 HTML，可用 [原包镜像](https://github.com/egoist/mygo/releases/download/nsis-3.13/nsis-3.13.zip)。将 ZIP 原样保存到源码根目录旁边。脚本先核对与官方公布值一致的 SHA-256，再临时解压编译器。无需安装 NSIS。

```text
ba63dffc4410ee89193e1cb5a41989991bd77c61068da17e3156d136b7b0b3d8
```

以下命令在源码根目录用 PowerShell 执行。构建脚本使用项目已有的 Python 3.12 和 PySide6。安装器和卸载器共用源码根目录的 `千千看图.ico`。欢迎和完成页面的侧栏取自运行目录内的 `_internal\千千看图.png`，按原始宽高比显示。

```powershell
.\.venv\Scripts\python.exe -B -X utf8 .\installer\build.py '.\dist\千千看图' '..\nsis-3.13.zip' '..\千千看图-1.4-安装包.exe'
```

1. 第一个参数指向完整的程序目录。构建器检查 x64 主程序、同内容屏保、Qt、内置模型、缩略图组件和说明。若附有 `release.json`，还会逐项核对产品、版本、文件清单与 SHA-256。
2. 第二个参数为编译器原包。使用 [NSIS 官方按用户安装示例](https://github.com/nsis-dev/nsis/blob/master/Examples/install-per-user.nsi) 的当前用户模式。其 Unicode 引导程序启动 x64 载荷，安装前会检查本机处理器体系结构。使用 NSIS 的 zlib 压缩和标准插件，参见 [许可证](https://nsis.sourceforge.io/License)。也评估了 [WiX 3](https://github.com/wixtoolset/wix3/releases)，本项目需要单文件中文向导和逐项卸载，选择 NSIS 便携编译器，省去 MSI 组件映射及额外构建工具。
3. 第三个参数必须是程序目录外未占用的输出文件。请留出约 500 MiB 临时空间，建议使用较短的构建目录。构建完成会打印安装包 SHA-256。以上命令省略了可选签名参数，生成未签名的安装器与卸载器。

## 为安装器和卸载器签名

如需签名，请使用当前用户证书存储中有权调用私钥的代码签名证书。将 Windows SDK 的 `signtool.exe` 所在目录加入本次构建进程的 `PATH`。参数 `--sign-thumbprint` 接受 40 位十六进制证书指纹，不含空格。公开证书不包含私钥，无法用于签署新文件。

```powershell
Get-Command signtool.exe -ErrorAction Stop
$thumbprint = Read-Host '请输入当前用户代码签名证书的 40 位指纹'
.\.venv\Scripts\python.exe -B -X utf8 .\installer\build.py '.\dist\千千看图' '..\nsis-3.13.zip' '..\千千看图-1.4-签名安装包.exe' --sign-thumbprint $thumbprint
```

构建期间，NSIS 分别调用签名工具签署卸载器和安装器，并向 DigiCert 时间戳服务请求 SHA-256 时间戳。签名命令失败会中止构建。此参数仅作用于这两个程序。主程序、屏保、缩略图组件和检测工具需在生成发行清单前另行签名。构建器要求屏保与主程序内容一致，签署主程序后请用其相同字节生成屏保。便携版 ZIP 的分离签名应在归档内容最终确定后生成。

## 卸载和验证

若曾手动启用文件关联或缩略图，先在应用中撤销相应登记。若启用了屏保，先切换系统屏保。退出应用后，在 Windows“设置 → 应用 → 已安装的应用”中选择“千千看图”卸载。安装器为每个用户保留一份安装记录，发现旧版或同版本的安装记录时会提示先卸载。

卸载程序核对当前用户的安装路径和包标识，按打包时生成的路径清单移除文件，只清理空目录。个人设置和清单外的文件会保留。请勿用个人文件替换包内同名文件。遇到占用或残余文件时，先检查提示，保留个人文件，然后重新卸载或为新版本选择另一个新目录。

开发验证可在一次性 Windows x64 沙盒中运行安装包和 `卸载千千看图.exe`，两者均支持大写 `/S` 静默参数。按以下步骤记录结果。

- 对照安装目录中的所有文件与构建输入的 SHA-256，另有 `卸载千千看图.exe`。
- 确认开始菜单及桌面的快捷方式目标和图标均指向本次安装的 `千千看图.exe`。在 `HKCU\Software\Microsoft\Windows\CurrentVersion\Uninstall\千千看图` 检查名称、版本、安装路径与卸载指令。显示名称与发布者均应为“千千看图”。
- 关闭测试程序，往安装目录放一个新的 `keep.txt` 后卸载。等待卸载子进程结束，核对主程序、屏保、快捷方式和卸载记录已移除，`keep.txt` 仍在。


param([string]$Zig = "$PSScriptRoot\.tool\ziglang\zig.exe")
$ErrorActionPreference = "Stop"
if (!(Test-Path -LiteralPath $Zig)) {
    throw "找不到 Zig 0.14.1 编译器，请参阅 thumbs/README.md。"
}
$Zig = (Resolve-Path -LiteralPath $Zig).Path
$cache = Join-Path $PSScriptRoot ".cache"
$oldGlobal = $env:ZIG_GLOBAL_CACHE_DIR
$oldLocal = $env:ZIG_LOCAL_CACHE_DIR
Push-Location -LiteralPath $PSScriptRoot
try {
    $env:ZIG_GLOBAL_CACHE_DIR = Join-Path $cache "global"
    $env:ZIG_LOCAL_CACHE_DIR = Join-Path $cache "local"
    $options = @("cc","-target","x86_64-windows-gnu","-std=c++17","-fno-exceptions","-fno-rtti",
                 "-nostdlib++","-nostdinc++","-Os","-s","-Wall","-Wextra","-Wno-cast-function-type-mismatch",
                 "-lgdi32","-lole32","-luuid")
    [void][IO.Directory]::CreateDirectory($cache)
    & $Zig rc /c 65001 brand.rc .cache/provider.res
    if ($LASTEXITCODE -ne 0) { throw "缩略图组件资源编译失败 ($LASTEXITCODE)" }
    & $Zig rc /c 65001 /d PROBE brand.rc .cache/probe.res
    if ($LASTEXITCODE -ne 0) { throw "检测工具资源编译失败 ($LASTEXITCODE)" }
    & $Zig @options -shared provider.cpp exports.def .cache/provider.res -o 千千看图缩略图.dll -lwindowscodecs
    if ($LASTEXITCODE -ne 0) { throw "缩略图组件编译失败 ($LASTEXITCODE)" }
    & $Zig @options -municode probe.cpp .cache/probe.res -o 千千看图缩略图检测.exe -lshlwapi
    if ($LASTEXITCODE -ne 0) { throw "缩略图检测工具编译失败 ($LASTEXITCODE)" }
    Get-FileHash -LiteralPath '千千看图缩略图.dll','千千看图缩略图检测.exe' -Algorithm SHA256
}
finally {
    $env:ZIG_GLOBAL_CACHE_DIR = $oldGlobal
    $env:ZIG_LOCAL_CACHE_DIR = $oldLocal
    Pop-Location
}

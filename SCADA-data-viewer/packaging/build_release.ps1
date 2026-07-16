param(
    [string]$Version = "0.1.0"
)

$ErrorActionPreference = "Stop"
$PhysicalRoot = [System.IO.Path]::GetFullPath((Join-Path $PSScriptRoot ".."))
$DriveLetter = $null
foreach ($candidate in @("S", "R", "Q", "P")) {
    if (-not (Test-Path -LiteralPath "${candidate}:\")) {
        $DriveLetter = $candidate
        break
    }
}
if (-not $DriveLetter) {
    throw "没有可用于中文路径兼容构建的临时盘符。"
}

& subst.exe "${DriveLetter}:" $PhysicalRoot
if ($LASTEXITCODE -ne 0) {
    throw "无法创建临时构建盘符。"
}

try {
    # PyInstaller/Qt 在部分 Windows 环境中不能正确处理中文构建路径。
    # 临时盘符只用于构建，所有文件仍实际保存在项目目录内。
    $Root = "${DriveLetter}:\"
    $Python = Join-Path $Root ".build-env\Scripts\python.exe"
    $ReleaseRoot = [System.IO.Path]::GetFullPath((Join-Path $Root "release"))
    $WorkRoot = [System.IO.Path]::GetFullPath((Join-Path $Root "build\pyinstaller"))
    $SpecRoot = [System.IO.Path]::GetFullPath((Join-Path $Root "build\spec"))
    $PackagingRoot = Join-Path $Root "packaging"
    $AppName = "SCADA本地数据查看器_v$Version"
    $ReleaseDir = Join-Path $ReleaseRoot $AppName
    $ZipPath = Join-Path $ReleaseRoot "$AppName.zip"

    if (-not $ReleaseRoot.StartsWith($Root, [System.StringComparison]::OrdinalIgnoreCase)) {
        throw "发行目录不在项目工作区内。"
    }
    if (-not $WorkRoot.StartsWith($Root, [System.StringComparison]::OrdinalIgnoreCase)) {
        throw "构建目录不在项目工作区内。"
    }
    if (-not (Test-Path -LiteralPath $Python)) {
        throw "未找到隔离构建环境：$Python"
    }

    New-Item -ItemType Directory -Force -Path $ReleaseRoot, $WorkRoot, $SpecRoot | Out-Null
    $env:MPLCONFIGDIR = Join-Path $WorkRoot "mplconfig"
    New-Item -ItemType Directory -Force -Path $env:MPLCONFIGDIR | Out-Null
    if (Test-Path -LiteralPath $ReleaseDir) {
        Remove-Item -LiteralPath $ReleaseDir -Recurse -Force
    }
    if (Test-Path -LiteralPath $ZipPath) {
        Remove-Item -LiteralPath $ZipPath -Force
    }

    & $Python -m PyInstaller `
        --noconfirm `
        --clean `
        --windowed `
        --onedir `
        --name $AppName `
        --version-file (Join-Path $PackagingRoot "version_info.txt") `
        --distpath $ReleaseRoot `
        --workpath $WorkRoot `
        --specpath $SpecRoot `
        --paths $Root `
        --hidden-import openpyxl `
        --hidden-import xlrd `
        --exclude-module tkinter `
        (Join-Path $Root "main.py")

    if ($LASTEXITCODE -ne 0) {
        throw "PyInstaller 构建失败，退出代码：$LASTEXITCODE"
    }

    Copy-Item -LiteralPath (Join-Path $PackagingRoot "使用说明.txt") -Destination $ReleaseDir
    Copy-Item -LiteralPath (Join-Path $Root "README.md") -Destination $ReleaseDir
    if (Test-Path -LiteralPath (Join-Path $Root "sample_data")) {
        Copy-Item -LiteralPath (Join-Path $Root "sample_data") -Destination (Join-Path $ReleaseDir "示例数据") -Recurse
    }

    $ExePath = Join-Path $ReleaseDir "$AppName.exe"
    $ExeHash = (Get-FileHash -Algorithm SHA256 -LiteralPath $ExePath).Hash
    @(
        "版本：v$Version"
        "EXE SHA256：$ExeHash"
        "构建时间：$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss zzz')"
    ) | Set-Content -LiteralPath (Join-Path $ReleaseDir "版本信息.txt") -Encoding UTF8

    Compress-Archive -LiteralPath $ReleaseDir -DestinationPath $ZipPath -CompressionLevel Optimal
    $ZipHash = (Get-FileHash -Algorithm SHA256 -LiteralPath $ZipPath).Hash
    @(
        "$AppName.zip"
        "SHA256：$ZipHash"
    ) | Set-Content -LiteralPath (Join-Path $ReleaseRoot "$AppName`_SHA256.txt") -Encoding UTF8

    $PhysicalReleaseDir = Join-Path $PhysicalRoot "release\$AppName"
    $PhysicalZipPath = Join-Path $PhysicalRoot "release\$AppName.zip"
    Write-Host "发行目录：$PhysicalReleaseDir"
    Write-Host "ZIP 包：$PhysicalZipPath"
    Write-Host "ZIP SHA256：$ZipHash"
}
finally {
    & subst.exe "${DriveLetter}:" /D
}

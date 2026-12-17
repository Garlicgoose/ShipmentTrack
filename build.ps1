# -*- coding: utf-8 -*-
# Shipment Track 一键打包脚本（Windows PowerShell）
# 1) PyArmor 混淆授权核心
# 2) PyInstaller 构建 onedir
# 3) NSIS 生成独立 EXE 安装包
# 使用系统已安装的 Edge/Chrome，不复制浏览器进安装目录。

param(
    [string]$DistRoot = "",
    [string]$MakeNsis = "makensis.exe",
    [string]$AuthorizationRoot = ""
)

$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

$distBase = if ($DistRoot) { [IO.Path]::GetFullPath($DistRoot) } else { Join-Path $PSScriptRoot "dist" }
$dist = Join-Path $distBase "Shipment Track"
$dataDir = Join-Path $dist "data"
if (Test-Path $dataDir) {
    foreach ($runtimeFile in @('settings.json', 'machine_id', 'authorization.cache', 'authorization.revision')) {
        if (Test-Path (Join-Path $dataDir $runtimeFile)) {
            throw "输出目录包含运行数据；请用 -DistRoot 指定新的空目录：$dataDir"
        }
    }
}
$authObfuscated = Join-Path $PSScriptRoot "build\auth_obfuscated"
$authRuntime = Join-Path $PSScriptRoot "build\auth_runtime"
$authorizationSource = if ($AuthorizationRoot) {
    Resolve-Path $AuthorizationRoot
} else {
    $installed = python -c "import authorization, pathlib; print(pathlib.Path(authorization.__file__).resolve().parent.parent)"
    if ($LASTEXITCODE) { throw "Provide -AuthorizationRoot" }
    Resolve-Path $installed
}
$authorizationPackage = Resolve-Path (Join-Path $authorizationSource "authorization")
$env:SHIPMENTTRACK_AUTHORIZATION_SOURCE = [string]$authorizationSource

Write-Host "=== Step 1: obfuscate authorization core ==="
pyarmor gen -O $authObfuscated -r license.py $authorizationPackage
if ($LASTEXITCODE -ne 0) { throw "PyArmor authorization obfuscation failed." }
pyarmor gen -O (Join-Path $authObfuscated 'modules') modules/control_runtime.py modules/device_rules.py modules/runtime_access.py modules/runtime_bridge.py modules/expiry.py
if ($LASTEXITCODE -ne 0) { throw 'PyArmor runtime protection failed.' }
foreach ($protectedModule in @('control_runtime','device_rules','runtime_access','runtime_bridge','expiry')) {
  if (-not (Test-Path -LiteralPath (Join-Path $authObfuscated "modules\$protectedModule.py"))) { throw "Protected module missing: $protectedModule" }
}
New-Item -ItemType Directory -Path $authRuntime -Force | Out-Null
Copy-Item (Join-Path $authObfuscated "pyarmor_runtime_000000") `
    -Destination $authRuntime -Recurse -Force

Write-Host "=== Step 2: PyInstaller build ==="
python -m PyInstaller ShipmentTrack.spec --noconfirm --clean --distpath $distBase
if ($LASTEXITCODE -ne 0) { throw "PyInstaller build failed." }
# PyInstaller 删不掉被占用的 dist 时会报错但退出码不一定可靠，必须确认 exe 真的更新了
if (-not (Test-Path (Join-Path $dist "Shipment Track.exe"))) {
    throw "PyInstaller 没有生成 $dist\Shipment Track.exe（dist 可能被占用）"
}

python (Join-Path $PSScriptRoot "scripts\trim_dist.py") --dist $dist
if ($LASTEXITCODE -ne 0) { throw "dist trimming failed." }
python (Join-Path $PSScriptRoot "scripts\package_exe.py") $dist $MakeNsis
if ($LASTEXITCODE -ne 0) { throw "EXE installer build failed." }

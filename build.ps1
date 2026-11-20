# -*- coding: utf-8 -*-
# Shipment Track 一键打包脚本（Windows PowerShell）
# 1) PyArmor 混淆授权核心
# 2) PyInstaller 构建 onedir
# 3) 将默认 JSON 复制到 data 文件夹，并复制使用说明
# 使用系统已安装的 Edge/Chrome，不复制浏览器进安装目录。

param(
    [string]$DistRoot = "",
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
    Resolve-Path (Join-Path $PSScriptRoot "..\..\python_modules\authorization")
}
$authorizationPackage = Resolve-Path (Join-Path $authorizationSource "authorization")
$env:SHIPMENTTRACK_AUTHORIZATION_SOURCE = [string]$authorizationSource

Write-Host "=== Step 1: obfuscate authorization core ==="
pyarmor gen -O $authObfuscated -r license.py $authorizationPackage
if ($LASTEXITCODE -ne 0) { throw "PyArmor authorization obfuscation failed." }
pyarmor gen -O (Join-Path $authObfuscated 'modules') modules/control_runtime.py modules/device_rules.py modules/runtime_access.py modules/runtime_bridge.py
if ($LASTEXITCODE -ne 0) { throw 'PyArmor runtime protection failed.' }
foreach ($protectedModule in @('control_runtime','device_rules','runtime_access','runtime_bridge')) {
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

Write-Host "=== Step 3: copy data defaults & readme ==="
New-Item -ItemType Directory -Path $dataDir -Force | Out-Null
Copy-Item (Join-Path $PSScriptRoot "filename_mappings.json") -Destination $dataDir -Force
Copy-Item (Join-Path $PSScriptRoot "delivery_status_mappings.json") -Destination $dataDir -Force
Copy-Item (Join-Path $PSScriptRoot "使用说明.txt") -Destination $dist -Force

Write-Host "=== Step 4: trim unused runtime files ==="
python (Join-Path $PSScriptRoot "scripts\trim_dist.py") --dist $dist
if ($LASTEXITCODE -ne 0) { throw "dist trimming failed." }

Write-Host "=== Step 5: create complete Windows archive ==="
$versionSource = Get-Content (Join-Path $PSScriptRoot "modules\app_updater.py") -Raw
$versionMatch = [regex]::Match($versionSource, 'CURRENT_VERSION\s*=\s*"([^"]+)"')
if (-not $versionMatch.Success) { throw "Unable to read CURRENT_VERSION." }
$archive = Join-Path $distBase ("ShipmentTrack-{0}-windows-x64.zip" -f $versionMatch.Groups[1].Value)
if (Test-Path $archive) { Remove-Item -LiteralPath $archive -Force }
Compress-Archive -LiteralPath $dist -DestinationPath $archive -CompressionLevel Optimal
if (-not (Test-Path $archive)) { throw "Release archive was not created: $archive" }

Write-Host "=== Done ==="
Write-Host "输出目录: $dist"
Write-Host "完整发布包: $archive"
Write-Host "启动: $dist\Shipment Track.exe"
Write-Host "首次运行请在设置页选择并检测已安装的 Edge 或 Google Chrome。"

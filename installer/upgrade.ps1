# 压缩包用户和可执行安装程序共用同一套安装逻辑。
param([string]$Target = "", [switch]$Force, [switch]$NoStart)
$ErrorActionPreference = "Stop"
$python = "python.exe"
if ($Target -and (Test-Path -LiteralPath (Join-Path $Target "venv\Scripts\python.exe"))) {
    $python = Join-Path $Target "venv\Scripts\python.exe"
}
$options = @()
if ($Target) { $options += @("-Target", $Target) }
if ($Force) { $options += "-Force" }
if ($NoStart) { $options += "-NoStart" }
& $python (Join-Path $PSScriptRoot "launcher.py") @options
exit $LASTEXITCODE

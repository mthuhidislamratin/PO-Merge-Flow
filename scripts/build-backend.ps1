$ErrorActionPreference = "Stop"

$root = Split-Path -Parent $PSScriptRoot
$python = Join-Path $root "backend\.venv\Scripts\python.exe"
$entrypoint = Join-Path $root "backend\packaged_backend.py"
$dist = Join-Path $root "electron\binaries"
$work = Join-Path $root "electron\build"
$target = Join-Path $dist "po-mergeflow-backend.exe"

if (-not (Test-Path $python)) {
  throw "Missing backend virtual environment. Run backend\.venv\Scripts\python.exe -m pip install -r backend\requirements.txt first."
}

New-Item -ItemType Directory -Force -Path $dist | Out-Null
New-Item -ItemType Directory -Force -Path $work | Out-Null
Remove-Item $target -Force -ErrorAction SilentlyContinue

& $python -m PyInstaller `
  --noconfirm `
  --clean `
  --onefile `
  --console `
  --name po-mergeflow-backend `
  --distpath $dist `
  --workpath $work `
  --specpath $work `
  --add-data "$root\backend\app\migrations;app\migrations" `
  --add-data "$root\backend\app\services\supplier_registry.json;app\services" `
  $entrypoint

Write-Host "Built $target"
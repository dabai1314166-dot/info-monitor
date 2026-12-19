$ErrorActionPreference = "Stop"
Set-Location -LiteralPath $PSScriptRoot
$python = ".\.venv\Scripts\python.exe"
if (-not (Test-Path $python)) {
    py -3 -m venv .venv
    if ($LASTEXITCODE) { throw "venv failed" }
}
& $python -m pip install --disable-pip-version-check -r requirements.txt "pyinstaller>=6.20,<7"
if ($LASTEXITCODE) { throw "Dependency installation failed" }
& $python -m PyInstaller --noconfirm --clean --onefile --windowed --name "信息监控台" `
    --collect-all streamlink --collect-all streamlink_cli --copy-metadata streamlink `
    --collect-all playwright main.py
if ($LASTEXITCODE) { throw "Build failed" }

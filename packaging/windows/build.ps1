# Builds dist\CoCleaner-<version>.exe. Needs Python 3.12 and: pip install pyinstaller
$ErrorActionPreference = "Stop"
Set-Location (Join-Path $PSScriptRoot "..\..")
$version = python -c "import cocleaner; print(cocleaner.__version__)"
python -m PyInstaller --noconfirm --onefile --windowed --name "CoCleaner-$version" --paths . `
  --icon "$PWD/packaging/windows/cocleaner.ico" --add-data "$PWD/packaging/windows/cocleaner.ico;." `
  --specpath build packaging/windows/run.py
if ($LASTEXITCODE) { exit $LASTEXITCODE }

$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$python = Join-Path $root '.venv\Scripts\python.exe'

if (-not (Test-Path $python)) {
    throw "Python environment not found: $python"
}

& $python (Join-Path $PSScriptRoot 'make_icon.py')
& $python -m PyInstaller --noconfirm --clean (Join-Path $PSScriptRoot 'SquadMapCalculator.spec')
if ($LASTEXITCODE -ne 0) {
    throw "PyInstaller failed with exit code $LASTEXITCODE. The installer was not created."
}

$candidates = @(
    $env:ISCC,
    (Join-Path $env:LOCALAPPDATA 'Programs\InnoSetup6\ISCC.exe'),
    'C:\Program Files (x86)\Inno Setup 6\ISCC.exe',
    'C:\Program Files\Inno Setup 6\ISCC.exe'
) | Where-Object { $_ -and (Test-Path $_) }
if (-not $candidates) {
    throw 'Inno Setup 6 (ISCC.exe) was not found. Install Inno Setup 6 first.'
}

& ($candidates | Select-Object -First 1) (Join-Path $PSScriptRoot 'installer.iss')
if ($LASTEXITCODE -ne 0) {
    throw "Inno Setup failed with exit code $LASTEXITCODE."
}
Write-Host "Installer created in $root\dist"

# Installs Rafiq for this user in ~\.rafiq. Safe to run again: it updates.
param([switch]$InstallPython, [switch]$NoShortcut)
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
$app = Join-Path (Split-Path $PSScriptRoot -Parent) 'app'
$root = Join-Path $env:USERPROFILE '.rafiq'
$venv = Join-Path $root 'venv'
$py = Join-Path $venv 'Scripts\python.exe'

function Test-Exit([string]$what) { if ($LASTEXITCODE -ne 0) { throw "$what failed (exit $LASTEXITCODE)" } }

function Find-Python {
    $tries = @(@('py', '-3.13'), @('py', '-3.12'), @('py', '-3.11'), @('python'))
    foreach ($t in $tries) {
        if (-not (Get-Command $t[0] -ErrorAction SilentlyContinue)) { continue }
        $rest = @($t | Select-Object -Skip 1)
        try { $out = & $t[0] @rest -c "import sys,struct;print(sys.executable if (3,11)<=sys.version_info[:2]<=(3,13) and struct.calcsize('P')==8 else '')" 2>$null } catch { continue }
        if ($LASTEXITCODE -eq 0 -and $out) { return "$out".Trim() }
    }
}

if (-not [Environment]::Is64BitOperatingSystem -or [Environment]::OSVersion.Version.Build -lt 19041) { throw 'Rafiq needs 64-bit Windows 10 (2004) or newer.' }
if (-not (Test-Path $py)) {
    $base = Find-Python
    if (-not $base -and $InstallPython) {
        winget install --id Python.Python.3.12 --exact --scope user --silent --accept-source-agreements --accept-package-agreements
        Test-Exit 'Python install'
        $base = Join-Path $env:LOCALAPPDATA 'Programs\Python\Python312\python.exe'
        if (-not (Test-Path $base)) { throw 'Python was installed; open a new terminal and run this again.' }
    }
    if (-not $base) { throw 'Python 3.11, 3.12 or 3.13 (64-bit) was not found. Run this again with -InstallPython.' }
    Write-Host "Creating the environment with $base"
    New-Item -ItemType Directory -Force $root | Out-Null
    & $base -m venv $venv
    Test-Exit 'venv'
}

if (Get-CimInstance Win32_Process -Filter "Name='pythonw.exe'" | Where-Object { $_.CommandLine -match '-m rafiq run' }) {
    & $py -m rafiq stop | Out-Null
    Start-Sleep 3
}
Write-Host 'Installing packages (a few minutes the first time)'
# Built from a copy, so nothing is written into the skill folder.
$build = Join-Path ([IO.Path]::GetTempPath()) ("rafiq-" + [guid]::NewGuid().ToString('N').Substring(0, 8))
Copy-Item $app $build -Recurse
try {
    & $py -m pip install --quiet --disable-pip-version-check --upgrade $build
    Test-Exit 'Package install'
    & $py -m pip install --quiet --disable-pip-version-check --force-reinstall --no-deps $build
    Test-Exit 'Rafiq install'
} finally { Remove-Item $build -Recurse -Force -ErrorAction SilentlyContinue }

Write-Host 'Getting the speech model'
& $py -c "from rafiq.config import Config; from rafiq.ears import Transcriber; Transcriber(Config.load().whisper_model).load()"
Test-Exit 'Speech model'

if (-not $NoShortcut) {
    $lnk = (New-Object -ComObject WScript.Shell).CreateShortcut((Join-Path ([Environment]::GetFolderPath('Programs')) 'Rafiq.lnk'))
    $lnk.TargetPath = Join-Path $venv 'Scripts\pythonw.exe'
    $lnk.Arguments = '-m rafiq run'
    $lnk.WorkingDirectory = $root
    $lnk.Description = 'Rafiq voice assistant'
    $lnk.Save()
}
& $py -m rafiq doctor
Test-Exit 'Self-check'
Write-Host 'Done. Open Rafiq from the Start menu.'

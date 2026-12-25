# Removes Rafiq, its settings, its key and its shortcut.
$ErrorActionPreference = 'Stop'
$root = Join-Path $env:USERPROFILE '.rafiq'
$py = Join-Path $root 'venv\Scripts\python.exe'
if (Test-Path $py) {
    & $py -m rafiq stop
    & $py -m rafiq forget-key
    & $py -m rafiq autostart off
    Start-Sleep 3
}
$lnk = Join-Path ([Environment]::GetFolderPath('Programs')) 'Rafiq.lnk'
if (Test-Path $lnk) { Remove-Item $lnk }
if (Test-Path $root) { Remove-Item $root -Recurse -Force }
Write-Host 'Rafiq was removed. The speech model stays in ~\.cache\huggingface, where other programs may use it.'

# Installs PeriodClips for this user: Python environment, FFmpeg and a desktop shortcut.
param([switch]$NoStart, [switch]$NoShortcut)
$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot
function Have($name) { [bool](Get-Command $name -ErrorAction SilentlyContinue) }
function Refresh { $env:Path = [Environment]::GetEnvironmentVariable('Path', 'Machine') + ';' + [Environment]::GetEnvironmentVariable('Path', 'User') + ';' + $env:Path }
function Get-Tool($command, $package) {
  if (Have $command) { return }
  if (-not (Have 'winget')) { throw "Falta $command y este Windows no tiene winget. Instala $package a mano y repite." }
  Write-Host "Instalando $package..."
  winget install --id $package -e --silent --accept-package-agreements --accept-source-agreements | Out-Null
  Refresh
  if (-not (Have $command)) { throw "No se pudo instalar $package. Cierra esta ventana, abre otra y repite." }
}
function Run { $exe, $rest = $args; & $exe @rest; if ($LASTEXITCODE) { throw "Fallo: $exe $rest" } }
try {
  Get-Tool 'uv' 'astral-sh.uv'
  Get-Tool 'ffmpeg' 'Gyan.FFmpeg'
  if (-not (Test-Path '.venv\Scripts\python.exe')) { Write-Host 'Preparando Python 3.12...'; Run uv venv --python 3.12 .venv }
  Write-Host 'Instalando componentes (unos minutos la primera vez)...'
  Run uv pip install --python .venv\Scripts\python.exe -r requirements.lock.txt
  Run .venv\Scripts\python.exe -c "import cv2, faster_whisper, fastapi, psutil, PIL"
  if (-not $NoShortcut) {
    $link = (New-Object -ComObject WScript.Shell).CreateShortcut((Join-Path ([Environment]::GetFolderPath('Desktop')) 'PeriodClips.lnk'))
    $link.TargetPath = 'wscript.exe'; $link.Arguments = '"' + (Join-Path $PSScriptRoot 'PeriodClips.vbs') + '"'
    $link.WorkingDirectory = $PSScriptRoot; $link.IconLocation = Join-Path $PSScriptRoot 'periodclips.ico'; $link.Save()
  }
  Write-Host 'Listo. PeriodClips se abre en http://127.0.0.1:8765'
  if (-not $NoStart) { Start-Process wscript.exe -ArgumentList ('"' + (Join-Path $PSScriptRoot 'PeriodClips.vbs') + '"') }
} catch { Write-Host ('ERROR: ' + $_.Exception.Message) -ForegroundColor Red; exit 1 }

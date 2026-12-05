# Installe ffmpeg (binaire statique) dans .\bin
# Usage : powershell -ExecutionPolicy Bypass -File setup.ps1

$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
$bin = Join-Path $root 'bin'
New-Item -ItemType Directory -Force -Path $bin | Out-Null

$existing = Join-Path $bin 'ffmpeg.exe'
if (Test-Path $existing) {
    Write-Host "ffmpeg est deja present : $existing" -ForegroundColor Green
    exit 0
}

$url = 'https://www.gyan.dev/ffmpeg/builds/ffmpeg-release-essentials.zip'
$zip = Join-Path $env:TEMP ('ffmpeg-' + [guid]::NewGuid().ToString('N') + '.zip')
$extract = Join-Path $env:TEMP ('ffmpeg-' + [guid]::NewGuid().ToString('N'))

Write-Host "Telechargement de ffmpeg depuis gyan.dev..." -ForegroundColor Cyan
try {
    Invoke-WebRequest -Uri $url -OutFile $zip -UseBasicParsing
} catch {
    Write-Host "Echec du telechargement : $($_.Exception.Message)" -ForegroundColor Red
    Write-Host "Verifiez votre connexion, ou installez ffmpeg manuellement (winget install Gyan.FFmpeg)." -ForegroundColor Yellow
    exit 1
}

Write-Host "Extraction..." -ForegroundColor Cyan
Expand-Archive -Path $zip -DestinationPath $extract -Force

$ffmpeg = Get-ChildItem -Path $extract -Recurse -Filter 'ffmpeg.exe' | Select-Object -First 1
$ffprobe = Get-ChildItem -Path $extract -Recurse -Filter 'ffprobe.exe' | Select-Object -First 1

if (-not $ffmpeg) {
    Write-Host "ffmpeg.exe introuvable dans l'archive." -ForegroundColor Red
    exit 1
}

Copy-Item $ffmpeg.FullName (Join-Path $bin 'ffmpeg.exe') -Force
if ($ffprobe) { Copy-Item $ffprobe.FullName (Join-Path $bin 'ffprobe.exe') -Force }

Remove-Item $extract -Recurse -Force -ErrorAction SilentlyContinue
Remove-Item $zip -Force -ErrorAction SilentlyContinue

Write-Host "ffmpeg installe dans $bin" -ForegroundColor Green

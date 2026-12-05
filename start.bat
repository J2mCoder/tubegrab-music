@echo off
setlocal
cd /d "%~dp0"

REM Si le serveur tourne deja, ouvrir simplement l'interface
python -c "import socket,sys; s=socket.socket(); s.settimeout(0.4); sys.exit(0 if s.connect_ex(('127.0.0.1',8765))==0 else 1)" >nul 2>nul
if not errorlevel 1 (
  start "" "http://127.0.0.1:8765"
  exit /b 0
)

where python >nul 2>nul
if errorlevel 1 (
  echo Python est introuvable. Installez-le depuis https://www.python.org/downloads/
  pause
  exit /b 1
)

python -c "import yt_dlp, mutagen" >nul 2>nul
if errorlevel 1 (
  echo Installation des dependances...
  python -m pip install -r requirements.txt
)

if not exist "bin\ffmpeg.exe" (
  echo ffmpeg est introuvable, telechargement...
  powershell -ExecutionPolicy Bypass -File setup.ps1
)

python server.py
pause

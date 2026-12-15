@echo off
cd /d "%~dp0"
echo ===== Shorts Clipper setup =====

rem ---- 1. Python
set PY=
where py >nul 2>nul && set PY=py -3
if not defined PY (where python >nul 2>nul && set PY=python)
if not defined PY (
  echo Python was not found. Install it from https://www.python.org/downloads/
  echo and TICK "Add Python to PATH" during install, then run setup.bat again.
  pause
  exit /b 1
)

rem ---- 2. Virtual environment + packages
if not exist venv\Scripts\python.exe (
  echo Creating virtual environment...
  %PY% -m venv venv
  if errorlevel 1 ( echo Could not create the virtual environment. & pause & exit /b 1 )
)
echo Installing Python packages (this can take a few minutes)...
venv\Scripts\python.exe -m pip install --upgrade pip
venv\Scripts\python.exe -m pip install -r requirements.txt
if errorlevel 1 ( echo Package install failed. Check your internet and run setup.bat again. & pause & exit /b 1 )

rem ---- 3. FFmpeg (full build with caption support) into the "ffmpeg" folder
if exist ffmpeg\bin\ffmpeg.exe (
  echo FFmpeg already installed in the ffmpeg folder.
  goto :done
)
echo Downloading FFmpeg (about 200 MB, one time only)...
powershell -NoProfile -ExecutionPolicy Bypass -Command ^
  "$ErrorActionPreference='Stop'; [Net.ServicePointManager]::SecurityProtocol=[Net.SecurityProtocolType]::Tls12; $ProgressPreference='SilentlyContinue';" ^
  "$zip=Join-Path $env:TEMP 'ffmpeg-win64.zip'; $tmp=Join-Path $env:TEMP 'ffmpeg-extract';" ^
  "Invoke-WebRequest 'https://github.com/BtbN/FFmpeg-Builds/releases/download/latest/ffmpeg-master-latest-win64-gpl.zip' -OutFile $zip;" ^
  "if (Test-Path $tmp) { Remove-Item $tmp -Recurse -Force }; Expand-Archive $zip -DestinationPath $tmp -Force;" ^
  "$bin=Get-ChildItem $tmp -Recurse -Filter ffmpeg.exe | Select-Object -First 1;" ^
  "New-Item -ItemType Directory -Force -Path 'ffmpeg\bin' | Out-Null;" ^
  "Copy-Item (Join-Path $bin.DirectoryName '*.exe') 'ffmpeg\bin\' -Force;" ^
  "Remove-Item $zip,$tmp -Recurse -Force"
if not exist ffmpeg\bin\ffmpeg.exe (
  echo.
  echo Automatic FFmpeg download failed. Do it by hand instead:
  echo   1. Open a new terminal and run:  winget install Gyan.FFmpeg
  echo   2. Close and reopen this window, then run setup.bat again.
  pause
  exit /b 1
)

:done
echo.
echo ===== Setup finished. Double-click start.bat to run the app. =====
pause

@echo off
cd /d "%~dp0"
if not exist venv\Scripts\python.exe (
  echo The app is not set up yet. Run setup.bat first.
  pause
  exit /b
)
if not exist ffmpeg\bin\ffmpeg.exe (
  where ffmpeg >nul 2>nul
  if errorlevel 1 (
    echo FFmpeg is missing. Run setup.bat first.
    pause
    exit /b
  )
)
set "PATH=%~dp0venv\Scripts;%~dp0ffmpeg\bin;%PATH%"
echo Starting Shorts Clipper... your browser will open in a moment.
echo Keep this window open while you use the app. Close it to stop the app.
venv\Scripts\python.exe -m streamlit run app.py
pause

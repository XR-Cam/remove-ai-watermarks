@echo off
rem Start the Remove AI Watermarks GUI (no console window).
rem First run: creates gui\.venv with PySide6. The watermark tool itself runs from the
rem repository folder and installs its own features the first time they are needed.
setlocal
cd /d "%~dp0"
rem uv's installer puts it in %USERPROFILE%\.local\bin, which an already-open Explorer
rem may not have on PATH yet; look there too.
set "PATH=%PATH%;%USERPROFILE%\.local\bin;%USERPROFILE%\.cargo\bin"
where uv >nul 2>nul
if errorlevel 1 (
  echo uv is required. Install it from https://docs.astral.sh/uv/getting-started/installation/
  echo Then run this file again.
  echo   powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"
  pause
  exit /b 1
)
uv sync --quiet
if errorlevel 1 (
  echo Could not set up the GUI environment. See the messages above.
  pause
  exit /b 1
)
start "" ".venv\Scripts\pythonw.exe" -m raiw_gui %*

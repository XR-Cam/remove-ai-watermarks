@echo off
rem Build a standalone Windows app with PyInstaller.
rem Output: gui\dist\RemoveAIWatermarksGUI\RemoveAIWatermarksGUI.exe  (gui\build and gui\dist are git-ignored)
rem The app still uses the remove-ai-watermarks tool from this repository (or from PATH, see Settings).
setlocal
cd /d "%~dp0"
rem uv's installer puts it in %USERPROFILE%\.local\bin, which an already-open Explorer
rem may not have on PATH yet; look there too.
set "PATH=%PATH%;%USERPROFILE%\.local\bin;%USERPROFILE%\.cargo\bin"
where uv >nul 2>nul
if errorlevel 1 (
  echo uv is required. Install it from https://docs.astral.sh/uv/getting-started/installation/
  echo Then run this file again.
  pause
  exit /b 1
)
uv sync --group build --quiet || goto :fail
uv run --group build pyinstaller --noconfirm --clean raiw_gui.spec || goto :fail
echo.
echo Built: %~dp0dist\RemoveAIWatermarksGUI\RemoveAIWatermarksGUI.exe
pause
exit /b 0
:fail
echo Build failed. See the messages above.
pause
exit /b 1

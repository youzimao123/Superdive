@echo off
setlocal
cd /d "%~dp0"

rem Build the windowed Superdive GUI as an onedir app and put it at the project root.
rem Root layout: Superdive.exe + _internal\   (no console window; starts in about a second)
".venv\Scripts\python.exe" -m PyInstaller --noconfirm --clean --onedir --windowed ^
  --name Superdive --paths . --distpath dist-gui --workpath build-gui ^
  --hidden-import pystray._win32 --hidden-import pystray._util.win32 ^
  --collect-all dashscope ^
  --collect-all sounddevice ^
  --icon assets\icon.ico packaging\superdive_gui_exe.py
if errorlevel 1 exit /b 1
if exist "_internal" rmdir /S /Q "_internal"
xcopy /E /I /Y "dist-gui\Superdive\*" "." >nul
echo Built GUI: %CD%\Superdive.exe  (needs the _internal folder next to it)

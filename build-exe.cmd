@echo off
setlocal
cd /d "%~dp0"

rem Single-file build -> dist\Superdive.exe  (slower first start: it unpacks itself)
".venv\Scripts\python.exe" -m PyInstaller --noconfirm --clean --onefile --console ^
  --name Superdive --paths . --distpath dist --workpath build ^
  packaging\superdive_exe.py
if errorlevel 1 exit /b 1
echo Single-file build: %CD%\dist\Superdive.exe
echo For the fast-starting project-root version, run build-fast-exe.cmd

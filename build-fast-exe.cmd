@echo off
setlocal
cd /d "%~dp0"

rem Build a fast-starting onedir launcher and put it at the project root.
rem Root: Superdive.exe + _internal\   (starts in about a second)
rem Single-file build is still available from build-exe.cmd -> dist\Superdive.exe
".venv\Scripts\python.exe" -m PyInstaller --noconfirm --clean --onedir --console ^
  --name Superdive --paths . --distpath dist-ondir --workpath build-ondir ^
  packaging\superdive_exe.py
if errorlevel 1 exit /b 1
xcopy /E /I /Y "dist-ondir\Superdive\*" "." >nul
echo Fast build ready: %CD%\Superdive.exe  (needs the _internal folder next to it)

@echo off
setlocal
cd /d "%~dp0"

rem Requires PyInstaller in the project venv:  .venv\Scripts\python.exe -m pip install pyinstaller
".venv\Scripts\python.exe" -m PyInstaller --noconfirm --clean --onefile --console ^
  --name Superdive --paths . --distpath dist --workpath build ^
  packaging\superdive_exe.py
if errorlevel 1 exit /b 1
copy /Y "dist\Superdive.exe" "Superdive.exe" >nul
echo Built: %CD%\Superdive.exe

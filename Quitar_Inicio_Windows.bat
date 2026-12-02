@echo off
chcp 65001 >nul
cd /d "%~dp0"
".venv\Scripts\python.exe" "app.py" --disable-startup
echo.
echo Listo. Antigravity Assistant fue quitado del inicio automatico de Windows.
pause

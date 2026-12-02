@echo off
chcp 65001 >nul
cd /d "%~dp0"
".venv\Scripts\python.exe" "app.py" --enable-startup
echo.
echo Listo. Antigravity Assistant se abrira automaticamente al iniciar Windows.
pause

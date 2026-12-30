@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo ============================================================
echo   TECO x NTU DCIM MVP - Live Multi-Protocol Demo Launcher
echo ============================================================
where python >nul 2>nul
if %errorlevel%==0 (
    python run_demo.py
) else (
    "%LOCALAPPDATA%\Programs\Python\Python312\python.exe" run_demo.py
)
pause

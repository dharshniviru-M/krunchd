@echo off
title Order-to-Audit
cd /d "%~dp0"
echo ==========================================
echo   Order-to-Audit - starting, please wait
echo ==========================================
set PY=python
where python >nul 2>nul || set PY=py
where %PY% >nul 2>nul || (echo. & echo Python is not installed. Install it from https://www.python.org/downloads/ & echo and tick "Add python.exe to PATH" during install. & pause & exit /b)
echo Installing packages (first time takes 1-2 minutes)...
%PY% -m pip install -r requirements.txt
echo.
echo App starting... browser will open at http://localhost:8000
echo Login: admin / admin123   (DO NOT close this window while using the app)
start "" /min cmd /c "timeout /t 5 >nul & start http://localhost:8000"
%PY% run.py
pause

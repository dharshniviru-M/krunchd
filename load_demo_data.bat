@echo off
title Load demo data
cd /d "%~dp0"
echo This REPLACES all data with 7 weeks of sample history + the benchmark day,
echo so the dashboard charts have lots to show.
echo Close the app window (start.bat) first.
pause
set PY=python
where python >nul 2>nul || set PY=py
%PY% seed.py --reset --demo
echo Done. Now double-click start.bat
pause

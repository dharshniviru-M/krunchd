@echo off
title Reset to benchmark data
cd /d "%~dp0"
echo This REPLACES all data with the clean section-5 master data (use before recording the demo video).
echo Close the app window (start.bat) first.
pause
set PY=python
where python >nul 2>nul || set PY=py
%PY% seed.py --reset
echo Done. Now double-click start.bat
pause

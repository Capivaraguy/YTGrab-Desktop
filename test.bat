@echo off
cd /d "%~dp0"
where py >nul 2>nul || (echo Python is missing. Install it from python.org, then run this again. & pause & exit /b 1)
py -3 YTGrab.pyw
if errorlevel 1 pause

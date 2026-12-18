@echo off
setlocal
title AuditForge Server (Port 8001)
cd /d "%~dp0"

set "PY=.venv\Scripts\python.exe"
set "URL_APP=http://127.0.0.1:8001/app"
set "URL_LAUNCH=http://127.0.0.1:8001/launch"

if not exist "%PY%" (
  echo [ERROR] Python virtual environment not found at "%~dp0.venv".
  echo Please run: python -m venv .venv ^&^& .venv\Scripts\pip install -r requirements.txt
  pause
  exit /b 1
)

echo ========================================================
echo   AuditForge - Website Audit ^& B2B Lead Engine
echo   Workspace:    %URL_APP%
echo   Sales Page:   %URL_LAUNCH%
echo   Swagger Docs: http://127.0.0.1:8001/docs
echo ========================================================
echo.

REM If AuditForge is already running on port 8001, open the browser immediately
"%PY%" -c "import sys, urllib.request; r = urllib.request.urlopen('http://127.0.0.1:8001/api/health', timeout=1.5); sys.exit(0 if r.status == 200 else 1)" >nul 2>&1
if %ERRORLEVEL%==0 (
  echo AuditForge is already running on port 8001!
  echo Opening %URL_APP% in your browser...
  start "" "%URL_APP%"
  timeout /t 2 /nobreak >nul
  exit /b 0
)

echo Starting AuditForge server on http://127.0.0.1:8001 ...
echo Your browser will open automatically in ~3 seconds.
echo (Keep this black window open while using AuditForge.)
echo.

REM Open default browser automatically after server finishes booting
start /b "" "%PY%" -c "import time, webbrowser; time.sleep(2.5); webbrowser.open('http://127.0.0.1:8001/app')"

"%PY%" -m uvicorn app.main:app --host 127.0.0.1 --port 8001 --reload --no-use-colors
echo.
echo AuditForge server stopped.
pause

@echo off
setlocal
cd /d "%~dp0"
title Blackout
set PYTHONUTF8=1
if not exist ".venv\Scripts\python.exe" (
  echo Setting up Blackout for the first time...
  python -m venv .venv
  if errorlevel 1 (
    echo.
    echo Python was not found. Install Python 3.11 or newer from python.org, then run this file again.
    pause
    exit /b 1
  )
)
".venv\Scripts\python.exe" -c "import fastapi, uvicorn, playwright, httpx, pydantic" >nul 2>nul
if errorlevel 1 (
  echo Installing what Blackout needs. This happens once and needs the internet...
  ".venv\Scripts\python.exe" -m pip install -q -r requirements.txt
  if errorlevel 1 (
    echo.
    echo The installation did not finish. Check your internet connection and free disk space, then try again.
    pause
    exit /b 1
  )
)
".venv\Scripts\python.exe" -m blackout.server
pause

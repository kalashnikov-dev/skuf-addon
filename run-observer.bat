@echo off
setlocal enabledelayedexpansion
chcp 65001 >nul
title Skuf Observer (Bog A) - 127.0.0.1:8088
cd /d "%~dp0observer-service"

set "PORT=%~1"
if "%PORT%"=="" set "PORT=8088"
set "HOST=127.0.0.1"

echo ==================================================
echo   Skuf Observer (Bog A) - http://%HOST%:%PORT%
echo ==================================================
echo.

set "PY="
if defined OBSERVER_PYTHON call :TRY_PY "%OBSERVER_PYTHON%"
if not defined PY call :TRY_PY "%~dp0observer-service\.venv\Scripts\python.exe"
if not defined PY call :TRY_PY "%USERPROFILE%\miniconda3\python.exe"
if not defined PY call :TRY_PY "%USERPROFILE%\anaconda3\python.exe"
if not defined PY call :TRY_PY "%LOCALAPPDATA%\miniconda3\python.exe"
if not defined PY call :TRY_PY "%~d0\Users\%USERNAME%\miniconda3\python.exe"
if not defined PY (
  for /f "delims=" %%P in ('where python 2^>nul') do (
    if not defined PY call :TRY_PY "%%P"
  )
)

if not defined PY (
  echo [!] Python with uvicorn and google-genai not found.
  echo     Set OBSERVER_PYTHON to your Python executable or install dependencies:
  echo     pip install -r observer-service\requirements.txt
  echo.
  pause
  exit /b 1
)

echo Python: %PY%
echo Press Ctrl+C to stop observer-service.
echo.

"%PY%" -m uvicorn app.main:app --host %HOST% --port %PORT%
set "RC=%errorlevel%"
echo.
echo observer-service stopped (exit code %RC%).
if "%RC%" NEQ "0" pause
exit /b %RC%

:TRY_PY
set "_CAND=%~1"
if "%_CAND%"=="" exit /b 0
if not exist "%_CAND%" exit /b 0
"%_CAND%" -c "import uvicorn, google.genai" >nul 2>&1
if errorlevel 1 exit /b 0
set "PY=%_CAND%"
exit /b 0

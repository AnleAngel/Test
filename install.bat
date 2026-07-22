@echo off
REM ============================================================
REM Create .venv (if missing) and install requirements.txt.
REM Then runs scripts/check_encoding.py to verify .bat file
REM line endings and BOM.
REM Encoding rules: this file MUST stay pure ASCII + CRLF + UTF-8 BOM.
REM ============================================================
setlocal EnableExtensions EnableDelayedExpansion
chcp 65001 >nul

set "ROOT=%~dp0"
if "%ROOT:~-1%"=="\" set "ROOT=%ROOT:~0,-1%"

where python >nul 2>&1
if errorlevel 1 (
    echo [install] python not found in PATH. Install Python 3.12+ first.
    exit /b 1
)

if not exist "%ROOT%\.venv\Scripts\python.exe" (
    echo [install] Creating virtualenv .venv ...
    python -m venv "%ROOT%\.venv"
    if errorlevel 1 (
        echo [install] venv creation failed.
        exit /b 1
    )
) else (
    echo [install] .venv already exists, skipping creation.
)

echo [install] Upgrading pip ...
"%ROOT%\.venv\Scripts\python.exe" -m pip install --upgrade pip >nul 2>&1
if errorlevel 1 (
    echo [install] pip upgrade failed - ignored.
)

echo [install] Installing requirements ...
"%ROOT%\.venv\Scripts\python.exe" -m pip install -r "%ROOT%\requirements.txt"
if errorlevel 1 (
    echo [install] requirements install failed.
    exit /b 1
)

echo [install] Verifying batch file encoding ...
"%ROOT%\.venv\Scripts\python.exe" "%ROOT%\scripts\check_encoding.py"
if errorlevel 1 (
    echo [install] One or more .bat files are not CRLF+UTF-8-BOM or contain non-ASCII.
    echo [install] Run: python scripts\fix_bat_encoding.py
    exit /b 1
)

echo [install] Done. Double-click start_all.bat to launch.
endlocal
@echo off
REM ============================================================
REM Newproject one-click launcher.
REM Behavior:
REM   1. If .venv is missing, delegate to install.bat.
REM   2. If config.yaml is missing, copy from example and exit;
REM      user must fill paths before continuing.
REM   3. If .env is missing, copy from example and exit.
REM   4. Delegate the actual orchestration to scripts/run_all.py.
REM Encoding rules: this file MUST stay pure ASCII + CRLF + UTF-8 BOM.
REM See README.md "Batch file encoding rules" for details.
REM ============================================================
setlocal EnableExtensions EnableDelayedExpansion
chcp 65001 >nul

set "ROOT=%~dp0"
if "%ROOT:~-1%"=="\" set "ROOT=%ROOT:~0,-1%"

if not exist "%ROOT%\.venv\Scripts\python.exe" (
    echo [start_all] .venv not found, delegating to install.bat ...
    call "%ROOT%\install.bat"
    if errorlevel 1 (
        echo [start_all] install.bat failed
        exit /b 1
    )
)

if not exist "%ROOT%\config.yaml" (
    if exist "%ROOT%\config.example.yaml" (
        echo [start_all] config.yaml not found, copying from example.
        copy /Y "%ROOT%\config.example.yaml" "%ROOT%\config.yaml" >nul
        echo [start_all] Please edit config.yaml - set qwen_asr_model_path and gpt_sovits_project_root - before re-running.
        exit /b 1
    )
)

if not exist "%ROOT%\.env" (
    if exist "%ROOT%\.env.example" (
        echo [start_all] .env not found, copying from example.
        copy /Y "%ROOT%\.env.example" "%ROOT%\.env" >nul
        echo [start_all] Please edit .env - set DEEPSEEK_API_KEY - before re-running.
        exit /b 1
    )
)

"%ROOT%\.venv\Scripts\python.exe" "%ROOT%\scripts\run_all.py"
endlocal
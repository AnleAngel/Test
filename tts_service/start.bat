@echo off
REM ============================================================
REM Standalone TTS service launcher. Used when debugging TTS
REM without the main backend, or as a fallback by start_all.bat.
REM Behavior:
REM   1. Read TTS_PYTHON from environment, or
REM   2. Delegate to scripts/resolve_paths.py which parses
REM      config.yaml, expands ${var} placeholders, and prints
REM      KEY=VALUE lines.
REM   3. Run tts_service\server.py with the resolved interpreter.
REM Encoding rules: pure ASCII + CRLF + UTF-8 BOM.
REM ============================================================
setlocal EnableExtensions EnableDelayedExpansion
chcp 65001 >nul

set "SCRIPT_DIR=%~dp0"
set "ROOT=%SCRIPT_DIR%.."

REM Always re-parse config to keep things consistent with the main launcher.
REM Strategy: try .venv\Scripts\python.exe first; if missing, fall back to PATH python.
set "RESOLVE_PY=%ROOT%\.venv\Scripts\python.exe"
if not exist "%RESOLVE_PY%" set "RESOLVE_PY="

REM Parse config early so we can also pick up gpt_sovits_project_root
REM and add it to PATH (ffmpeg.exe lives there).
if defined RESOLVE_PY (
    for /f "usebackq tokens=1,* delims==" %%a in (`"%RESOLVE_PY%" "%ROOT%\scripts\resolve_paths.py"`) do (
        set "%%a=%%b"
    )
) else (
    where python >nul 2>&1
    if not errorlevel 1 (
        for /f "usebackq tokens=1,* delims==" %%a in (`python "%ROOT%\scripts\resolve_paths.py"`) do (
            set "%%a=%%b"
        )
    )
)
if defined gpt_sovits_project_root if exist "%gpt_sovits_project_root%\ffmpeg.exe" set "PATH=%gpt_sovits_project_root%;%PATH%"

if not defined TTS_PYTHON (
    echo [tts_service] TTS_PYTHON not resolved. Set env var TTS_PYTHON or fill config.yaml tts_python.
    exit /b 1
)

if not exist "%TTS_PYTHON%" (
    echo [tts_service] Python interpreter not found: "%TTS_PYTHON%"
    exit /b 1
)

"%TTS_PYTHON%" -B "%SCRIPT_DIR%server.py" %*
endlocal
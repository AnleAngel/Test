@echo off
REM ============================================================
REM Stop running services.
REM Reads logs\backend.pid and logs\tts.pid (written by run_all.py)
REM and force-kills each process tree.
REM Encoding rules: pure ASCII + CRLF + UTF-8 BOM.
REM ============================================================
setlocal EnableExtensions EnableDelayedExpansion
chcp 65001 >nul

set "ROOT=%~dp0"
if "%ROOT:~-1%"=="\" set "ROOT=%ROOT:~0,-1%"
set "LOGDIR=%ROOT%\logs"

set "STOPPED=0"

if exist "%LOGDIR%\backend.pid" (
    set /p BPID=<"%LOGDIR%\backend.pid"
    if not "!BPID!"=="" (
        echo [stop_all] killing backend pid=!BPID!
        taskkill /PID !BPID! /T /F >nul 2>&1
        set "STOPPED=1"
    )
    del /Q "%LOGDIR%\backend.pid" >nul 2>&1
)

if exist "%LOGDIR%\tts.pid" (
    set /p TPID=<"%LOGDIR%\tts.pid"
    if not "!TPID!"=="" (
        echo [stop_all] killing tts pid=!TPID!
        taskkill /PID !TPID! /T /F >nul 2>&1
        set "STOPPED=1"
    )
    del /Q "%LOGDIR%\tts.pid" >nul 2>&1
)

if "%STOPPED%"=="0" (
    echo [stop_all] no running services - logs\*.pid not present.
) else (
    echo [stop_all] done.
)
endlocal
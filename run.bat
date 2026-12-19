@echo off
REM ---------------------------------------------------------------------------
REM  Revora - Windows one-command launcher (thin entry point)
REM
REM  This file only prepares the console and hands over to run.ps1 in the SAME
REM  window. It deliberately does not open a second window: Ctrl+C must reach
REM  the PowerShell supervisor, which asks Y/N immediately (services run in
REM  their own process groups, so nothing starts dying before you answer).
REM  N keeps everything running and resumes the live log; Y tears both trees
REM  down and releases ports 8000 / 3000.
REM
REM  If cmd.exe does print "Terminate batch job (Y/N)?" and kills PowerShell
REM  anyway (answering Y, or closing the window), cleanup still happens: the
REM  backend and frontend are assigned to a Win32 Job Object created with
REM  JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE, so the kernel terminates both process
REM  trees the moment the supervisor's handles close.
REM
REM  Usage:  run.bat [--no-browser] [--check] [--reload] [--force] [--no-anim]
REM                  [--no-input] [--storage-url-file PATH]
REM                  [--help] [-BackendPort N] [-FrontendPort N]
REM ---------------------------------------------------------------------------
setlocal EnableExtensions

REM UTF-8 so the REVORA wordmark and box-drawing glyphs render correctly.
chcp 65001 >nul 2>&1

pushd "%~dp0" || (
    echo ERROR: could not enter the Revora repository directory.
    exit /b 1
)

if not exist "run.ps1" (
    echo ERROR: run.ps1 is missing next to run.bat.
    popd
    exit /b 1
)

REM Portable flags are translated to PowerShell switches; anything else (for
REM example "-BackendPort 8100") is forwarded unchanged.
set "PS_ARGS="
:parse
if "%~1"=="" goto launch
set "ARG=%~1"
if /I "%ARG%"=="--help"       ( set "PS_ARGS=%PS_ARGS% -Help"      & shift & goto parse )
if /I "%ARG%"=="-h"           ( set "PS_ARGS=%PS_ARGS% -Help"      & shift & goto parse )
if /I "%ARG%"=="--check"      ( set "PS_ARGS=%PS_ARGS% -Check"     & shift & goto parse )
if /I "%ARG%"=="--no-browser" ( set "PS_ARGS=%PS_ARGS% -NoBrowser" & shift & goto parse )
if /I "%ARG%"=="--reload"     ( set "PS_ARGS=%PS_ARGS% -Reload"    & shift & goto parse )
if /I "%ARG%"=="--force"      ( set "PS_ARGS=%PS_ARGS% -Force"     & shift & goto parse )
if /I "%ARG%"=="--no-anim"    ( set "PS_ARGS=%PS_ARGS% -NoAnim"    & shift & goto parse )
if /I "%ARG%"=="--no-input"   ( set "PS_ARGS=%PS_ARGS% -NoInput"   & shift & goto parse )
if /I "%ARG%"=="--storage-url-file" (
    set PS_ARGS=%PS_ARGS% -StorageUrlFile "%~2"
    shift & shift & goto parse
)
set "PS_ARGS=%PS_ARGS% %ARG%"
shift
goto parse

:launch
powershell.exe -NoProfile -NoLogo -ExecutionPolicy Bypass -File "%~dp0run.ps1" %PS_ARGS%
set "REVORA_EXIT=%ERRORLEVEL%"

REM A Ctrl+C interrupt is user-initiated, not a failure: map the conventional
REM codes (130, STATUS_CONTROL_C_EXIT) to a clean exit so no "Press any key"
REM pause appears after the supervisor already handled the confirmation.
if "%REVORA_EXIT%"=="130" set "REVORA_EXIT=0"
if "%REVORA_EXIT%"=="-1073741510" set "REVORA_EXIT=0"

REM On failure keep the diagnostics on screen; on a clean exit (including a
REM confirmed Y shutdown) just close without pausing.
if not "%REVORA_EXIT%"=="0" (
    echo.
    echo Revora exited with code %REVORA_EXIT%.
    pause
)

popd
endlocal & exit /b %REVORA_EXIT%

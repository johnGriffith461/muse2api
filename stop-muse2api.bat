@echo off
setlocal
cd /d "%~dp0"
title muse2api - stop
echo.
echo  ============================================
echo   muse2api  -  ONE-CLICK STOP
echo  ============================================
echo.
call "%~dp0deploy\windows\muse2api.bat" stop
set "RC=%ERRORLEVEL%"
if not "%RC%"=="0" (
    echo.
    echo  [X] Stop failed ^(exit code %RC%^).
    echo      Try running this script as Administrator.
) else (
    echo.
    echo  [OK] Service stopped.
)
echo.
if not defined MUSE_NO_PAUSE pause
exit /b %RC%

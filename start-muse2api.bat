@echo off
setlocal
cd /d "%~dp0"
title muse2api - start
echo.
echo  ============================================
echo   muse2api  -  ONE-CLICK START
echo  ============================================
echo.
call "%~dp0deploy\windows\muse2api.bat" start
set "RC=%ERRORLEVEL%"
if not "%RC%"=="0" (
    echo.
    echo  [X] Start failed ^(exit code %RC%^).
    echo      Check server.log in this folder for details.
) else (
    echo.
    echo  [OK] Service is up. Admin panel should open in your browser.
)
echo.
if not defined MUSE_NO_PAUSE pause
exit /b %RC%

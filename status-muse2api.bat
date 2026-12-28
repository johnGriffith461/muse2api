@echo off
setlocal
cd /d "%~dp0"
title muse2api - status
echo.
echo  ============================================
echo   muse2api  -  STATUS
echo  ============================================
echo.
call "%~dp0deploy\windows\muse2api.bat" status
echo.
if not defined MUSE_NO_PAUSE pause

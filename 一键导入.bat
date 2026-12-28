@echo off
chcp 65001 >nul
setlocal

REM ============================================================
REM  Muse2API 卡密一键导入
REM  用法：把卡密 txt 直接拖到这个 bat 上，或双击后拖入。
REM ============================================================

set "BASE=https://museapi.lovie.me"
set "HERE=%~dp0"
REM Key 不写进仓库：优先读环境变量 MUSE2API_KEY，其次读同目录的 muse2api.key。
REM 两者都在 .gitignore 里，不会被提交。
set "KEY=%MUSE2API_KEY%"
if "%KEY%"=="" if exist "%HERE%muse2api.key" set /p KEY=<"%HERE%muse2api.key"
if "%KEY%"=="" (
    echo [错误] 没找到 API Key。
    echo   请设置环境变量 MUSE2API_KEY，或在同目录放一个 muse2api.key 文件（内容只有 Key 一行）。
    pause
    exit /b 2
)
set "PY=python"

title Muse2API 卡密导入
echo ============================================================
echo   Muse2API 卡密一键导入
echo ============================================================
echo.

REM 检查 python
%PY% --version >nul 2>&1
if errorlevel 1 (
    where py >nul 2>&1
    if errorlevel 1 (
        echo [错误] 没找到 Python。请先安装 Python 3.8+，安装时勾选 "Add to PATH"。
        echo.
        pause
        exit /b 3
    )
    set "PY=py"
)

REM 取卡密文件：拖进来的优先，否则提示
set "FILE=%~1"
if "%FILE%"=="" (
    echo 请把卡密 txt 文件拖到这个窗口里，然后回车：
    set /p FILE=
)
if "%FILE%"=="" (
    echo [错误] 没给文件。
    pause
    exit /b 2
)

REM 去掉可能带的引号
set "FILE=%FILE:"=%"

if not exist "%FILE%" (
    echo [错误] 文件不存在：%FILE%
    pause
    exit /b 2
)

echo.
echo 卡密文件：%FILE%
echo 服务地址：%BASE%
echo.
echo ------------------------------------------------------------
echo  接下来会自动打开一个 Chrome 窗口逐个登录。
echo  - 请不要关掉那个窗口
echo  - 遇到绑卡页面会自动跳过该号
echo  - 遇到风控默认跳过，继续下一个
echo ------------------------------------------------------------
echo.
pause

%PY% "%HERE%tools\import_accounts.py" --file "%FILE%" --base "%BASE%" --key "%KEY%"

echo.
echo ============================================================
echo   跑完了。上面有每个号的成功/失败结果。
echo ============================================================
echo.
pause

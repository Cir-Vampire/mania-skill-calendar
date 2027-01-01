@echo off
chcp 65001 >nul
setlocal enabledelayedexpansion
title Mania 生涯日历 · 启动器
cd /d "%~dp0"

set "PY_CMD="
for %%P in (py python python3) do call :try_py %%P

if not defined PY_CMD (
    for /d %%D in ("%LOCALAPPDATA%\Programs\Python\Python3*") do call :try_py "%%~D\python.exe"
)
if not defined PY_CMD (
    for /d %%D in ("C:\Python3*") do call :try_py "%%~D\python.exe"
)

if not defined PY_CMD (
    echo [错误] 未检测到可用的 Python 3.10+（已跳过微软商店占位程序）。
    echo        请前往 https://www.python.org/downloads/ 下载安装 Python 3.10 或更高版本，
    echo        安装时请勾选 "Add Python to PATH"。
    pause
    exit /b 1
)

set "NODE_OK=0"
node -v >nul 2>nul && set "NODE_OK=1"
if "!NODE_OK!"=="0" if exist "C:\Program Files\nodejs\node.exe" (
    set "PATH=C:\Program Files\nodejs;%PATH%"
    set "NODE_OK=1"
)
if "!NODE_OK!"=="0" if exist "C:\Program Files (x86)\nodejs\node.exe" (
    set "PATH=C:\Program Files (x86)\nodejs;%PATH%"
    set "NODE_OK=1"
)

if "!NODE_OK!"=="0" (
    echo [错误] 未检测到 Node.js 18+，请前往 https://nodejs.org/ 安装 LTS 版本后重试。
    pause
    exit /b 1
)

echo 正在启动 Mania 生涯日历...
%PY_CMD% serve.py
if errorlevel 1 (
    echo.
    echo [提示] 程序已退出，按任意键关闭窗口...
    pause >nul
)
exit /b 0

:try_py
if defined PY_CMD exit /b 0
set "CAND=%~1"
if "%CAND%"=="" exit /b 0
"%CAND%" -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)" >nul 2>nul
if errorlevel 1 exit /b 0
set "PY_CMD="%CAND%""
exit /b 0

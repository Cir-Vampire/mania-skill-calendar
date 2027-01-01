@echo off
chcp 65001 >nul
setlocal enabledelayedexpansion
title osu!lazer 成绩精简打包工具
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
    echo [错误] 未检测到可用的 Python 3.10+。
    echo        请先安装 Python（勾选 Add Python to PATH）后重试。
    pause
    exit /b 1
)

%PY_CMD% "%~dp0pack_lazer_scores.py" %*
echo.
pause
exit /b 0

:try_py
if defined PY_CMD exit /b 0
set "CAND=%~1"
if "%CAND%"=="" exit /b 0
"%CAND%" -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)" >nul 2>nul
if errorlevel 1 exit /b 0
set "PY_CMD="%CAND%""
exit /b 0

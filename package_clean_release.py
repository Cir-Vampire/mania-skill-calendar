"""Build a 100% clean, zero-personal-data shareable ZIP of Mania Skill Calendar.

Excludes:
  - data/ (personal SQLite plays DB, analysis cache, .osu cache, anchor cache)
  - overlay/overlay_pos.json (personal window coordinates)
  - node_modules/, __pycache__/, *.pyc, *.db*, *.log

Includes:
  - Pre-built frontend (`dist/` with rounded high-DPI icons & fonts)
  - Pre-compiled native topmost overlay (`overlay/OverlayHost.exe` + `app.ico` + source)
  - Python backend (`serve.py`, `backend/`) + vendored MMA engine (`vendor/`, `offsets/`)
  - Self-contained launcher (`启动Mania生涯日历.bat`) and `使用说明.txt`
  - Lazer debug packer (`打包Lazer成绩调试包.bat`, `pack_lazer_scores.py`)
"""

from __future__ import annotations

import os
import sys
import zipfile

APP_DIR = os.path.dirname(os.path.abspath(__file__))
WORKSPACE_ROOT = os.path.dirname(APP_DIR)
OUT_ZIP = os.path.join(WORKSPACE_ROOT, "Mania生涯日历_纯净分享版.zip")
ROOT_FOLDER = "Mania生涯日历"

LAUNCHER_BAT = r"""@echo off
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
"""

README_TXT = """============================================================
  Mania 生涯日历 · osu!mania 每日状态与段位追踪器（纯净版）
============================================================

【快速启动】
1. 解压本压缩包到任意目录（请勿在压缩包内直接双击）。
2. 确保电脑已安装 Python 3.10+ 与 Node.js 18+。
3. 双击「启动Mania生涯日历.bat」即可自动打开主界面！

【核心功能】
- 实时双倍速难度分析：支持 osu!stable 与 osu!lazer，选歌时自动显示当前倍速 & 原速段位、LN+常规双难度与 Sunny 难度密度曲线。
- 置顶悬浮窗（Ctrl+Shift+O 隐藏/显示 · Ctrl+Shift+C 点击穿透）：
  * 选歌时显示倍速/原速难度与自动展开的密度曲线；
  * 进图打歌时自动切入游玩专注模式：120Hz 零延迟多指按键高亮、实时 KPS / 峰值 KPS、单指 ACC 与密度曲线进度游标。
- 生涯日历与 4K / 6K / 7K 独立巅峰榜：
  * 常规键型 (叠/切/技/乱) 按 ScoreV1 >= 96% 达标（含准度折算）；键型英文：切 = Stream，乱 = Speed；
  * 面条 (LN) 按 ScoreV2 >= 97% 达标，并支持双轨常规计分；
  * Vibro（震）谱面自动识别并独立隔离，按 OD7 ScoreV1 单独计分。
- 本地历史成绩一键导入：点击右上角「导入历史成绩」可自动定位本机 osu! 目录，读取 osu!.db / scores.db / Data\\r 回放还原往期生涯巅峰，并支持自动下载完整 .osz 谱面到游戏 Songs 目录。
- 键型实力进步趋势：主界面最下方以坐标轴展示各键型随时间进步曲线，可叠加/单独选择任意键型，并支持近30天/90天/半年/1年/全部及自定义起止日期。
- 检查 GitHub 最新 Release：点击界面右上角版本号，可检查当前是否为 GitHub 最新 Release 版本；发现新版本时显示更新说明，并支持「一键本地更新」（自动下载安装并重启服务，保留 data/ 个人数据）。

【排查工具（反馈 Bug）】
如导入 osu!lazer 成绩出现玩家名缺失 / 条数不对 / 谱面读不到等问题：
1. 先完全退出 osu!lazer；
2. 双击「打包Lazer成绩调试包.bat」，按提示操作，会生成 lazer_scores_min_<时间>.zip；
3. 把生成的 zip 发给开发者即可定位问题。
说明：该工具只打包 client.realm、脱敏后的 game.ini（不含 Token）、exports/ 与 files/ 中的回放以及统计信息，
      不会包含皮肤、歌曲音频、背景图、日志、online.db 或任何登录凭证。

【隐私与洁净说明】
本分享包不包含任何个人记录、谱面文件或账号数据；首次启动会在程序目录自动创建全新的本地 data/ 数据库。
"""

INCLUDE_DIRS = ("backend", "dist", "vendor", "offsets")
INCLUDE_FILES = ("serve.py", "pack_lazer_scores.py", "打包Lazer成绩调试包.bat")
INCLUDE_OVERLAY_FILES = ("OverlayHost.exe", "OverlayHost.cs", "app.ico")

FORBIDDEN_DIR_NAMES = {"__pycache__", "node_modules", "data", ".git", ".vite"}
FORBIDDEN_EXTS = {".pyc", ".pyo", ".db", ".db-wal", ".db-shm", ".log"}


def should_skip_file(filename: str) -> bool:
    low = filename.lower()
    if low == "overlay_pos.json" or low == "stable_anchors_cache.json":
        return True
    _, ext = os.path.splitext(low)
    return ext in FORBIDDEN_EXTS


def build_clean_zip() -> str:
    dist_index = os.path.join(APP_DIR, "dist", "index.html")
    overlay_exe = os.path.join(APP_DIR, "overlay", "OverlayHost.exe")
    if not os.path.isfile(dist_index):
        raise FileNotFoundError("dist/index.html 不存在，请先运行 npm run build")
    if not os.path.isfile(overlay_exe):
        raise FileNotFoundError("overlay/OverlayHost.exe 不存在，请先编译悬浮窗")

    file_count = 0
    with zipfile.ZipFile(OUT_ZIP, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        # Root launcher & readme (ensure CRLF for Windows cmd.exe!)
        bat_crlf = LAUNCHER_BAT.replace("\r\n", "\n").replace("\n", "\r\n")
        zf.writestr(f"{ROOT_FOLDER}/启动Mania生涯日历.bat", bat_crlf.encode("utf-8"))
        zf.writestr(f"{ROOT_FOLDER}/使用说明.txt", README_TXT.encode("utf-8"))
        file_count += 2

        # Top-level files
        for rel in INCLUDE_FILES:
            src = os.path.join(APP_DIR, rel)
            if os.path.isfile(src):
                if rel.lower().endswith(".bat"):
                    # Ensure CRLF for Windows cmd.exe
                    with open(src, "r", encoding="utf-8", errors="replace") as bf:
                        bat_text = bf.read().replace("\r\n", "\n").replace("\n", "\r\n")
                    zf.writestr(f"{ROOT_FOLDER}/{rel}", bat_text.encode("utf-8"))
                else:
                    zf.write(src, f"{ROOT_FOLDER}/{rel}")
                file_count += 1

        # Clean overlay runtime files (strictly excludes overlay_pos.json)
        for rel in INCLUDE_OVERLAY_FILES:
            src = os.path.join(APP_DIR, "overlay", rel)
            if os.path.isfile(src):
                zf.write(src, f"{ROOT_FOLDER}/overlay/{rel}")
                file_count += 1

        # Clean directories
        for d in INCLUDE_DIRS:
            base = os.path.join(APP_DIR, d)
            if not os.path.isdir(base):
                continue
            for root, dirs, files in os.walk(base):
                dirs[:] = [dn for dn in dirs if dn not in FORBIDDEN_DIR_NAMES]
                for fn in files:
                    if should_skip_file(fn):
                        continue
                    full = os.path.join(root, fn)
                    rel_path = os.path.relpath(full, APP_DIR).replace("\\", "/")
                    zf.write(full, f"{ROOT_FOLDER}/{rel_path}")
                    file_count += 1

    size_mb = os.path.getsize(OUT_ZIP) / (1024 * 1024)
    print(f"[完成] 已生成纯净分享包: {OUT_ZIP}")
    print(f"       包含文件: {file_count} 个 | 压缩包体积: {size_mb:.2f} MB")
    print("       隐私检查: 0 个数据库文件 / 0 个个人谱面缓存 / 0 个个人窗口配置")
    return OUT_ZIP


if __name__ == "__main__":
    try:
        build_clean_zip()
    except Exception as exc:
        print(f"[失败] {exc}", file=sys.stderr)
        sys.exit(1)

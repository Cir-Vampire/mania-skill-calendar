<div align="center">

<img src="public/icon.gif" alt="Mania 生涯日历" width="160" />

# Mania 生涯日历

**osu!mania 实时双倍速难度看板 · 五键型每日最佳状态日历 · 生涯巅峰追踪器**

[![Platform](https://img.shields.io/badge/Platform-Windows%2010%2F11%20x64-0078D6?logo=windows&logoColor=white)](#)
[![Python](https://img.shields.io/badge/Python-3.10%2B-3776AB?logo=python&logoColor=white)](#)
[![Node.js](https://img.shields.io/badge/Node.js-18%2B-339933?logo=nodedotjs&logoColor=white)](#)
[![React](https://img.shields.io/badge/React-18-61DAFB?logo=react&logoColor=black)](#)
[![Vite](https://img.shields.io/badge/Vite-6-646CFF?logo=vite&logoColor=white)](#)
[![osu!mania](https://img.shields.io/badge/osu!mania-4K%20%7C%206K%20%7C%207K-FF66AA?logo=osu&logoColor=white)](#)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

基于 [**LeoBlackMT/osumania_map_analyser**](https://github.com/LeoBlackMT/osumania_map_analyser) 难度与键型算法引擎打造 · 参考 osu!lazer 美术风格 · 暗色 / 亮色双主题

</div>

---

## 🖼️ 界面预览

<div align="center">
  <img src="docs/screenshot.png" alt="Mania 生涯日历主界面：4K 专属巅峰榜、每日键型状态日历与当日状态详情" width="100%" />
</div>

<p align="center"><sub>4K 专属巅峰榜（叠 / 切 / 技 / 乱 / 面）· 每日键型状态日历 · 当日五键型最佳与游玩流水记录（含准度折算）</sub></p>

## 📖 这是什么？

**Mania 生涯日历**是一个本地运行的 osu!mania 练习追踪工具。它在选歌时实时给出**当前倍速 + 原速**两套难度、星数与键型判断，在你进入谱面时切换到轻量置顶悬浮窗展示帧率无关的按键 / KPS / 密度曲线，并把每一局成绩按 **叠 / 切 / 技 / 乱 / 面** 五种常规键型自动归档到日历中（**震 · Vibro** 谱面自动识别并独立计分），形成你专属的「每日最佳状态」与「4K / 6K / 7K 独立生涯巅峰榜」。

- 🔒 **纯本地运行**：所有数据保存在程序目录的 SQLite 中，不上传任何服务器
- 👁️ **只读内存读取**：仅使用只读句柄读取 osu!stable / osu!lazer 状态，零注入、零修改
- ⚡ **不打扰打图**：分析在低优先级 Node 子进程中完成，游玩时自动降频静默

## ✨ 核心特性

### 🎯 实时双倍速难度（Mixed 全套算法引擎）

- 自动检测 **osu!stable**（32 位只读特征码 + 锚点缓存）与 **osu!lazer**（64 位偏移表 + CLI 元数据自省），并兼容 **tosu**（`127.0.0.1:24050`）零额外读取复用
- 自动定位 stable `Songs` 目录（内存 `BeatmapDirectory` / `osu!.<User>.cfg` / 注册表）与 lazer `storage.ini` / `%APPDATA%\osu\files` 数据仓
- 选歌时同时展示 **当前模组倍速**（DT 1.50x、HT 0.75x、Lazer 自定义 1.15x / 1.25x…）与 **原速 1.00x** 的：
  - 段位标签（如 `Jack α`、`Stream 10`、`LN 12`）
  - 星数（SR）
  - Sunny 难度密度曲线
  - Etterna MinaCalc MSD 技能拆解

### 🗂️ 五大键型 + Vibro 自动识别

| 键型 | 英文 | 识别范围 |
| --- | --- | --- |
| **叠** | `Jack` | Chordjack / Speedjack / Longjacks / Minijacks（如 `Jack α`、`Jack β`） |
| **切** | `Stream` | Jumpstream / Handstream / Jumptrill / Split Trill 多押切谱（如 `Stream α`） |
| **技** | `Tech` | Technical 变奏 / 复合卡手技术谱（如 `Tech α`、`Tech 10`） |
| **乱** | `Speed` | 高速单键楼梯 / 交互乱谱（如 `Speed α`） |
| **面** | `LN` | Long Note 长条 / 混合面谱，保留 MMA 原生等级标签（如 `LN 11`、`Hypersovae LN 16`） |
| **震** | `Vibro` | 高速震动连打谱（如 `Vibro 10`）；三路自动检测（谱面标题 / 难度名关键词、MinaCalc `JackSpeed ÷ Overall` 比值、高 BPM Longjack 簇），按 **OD7 ScoreV1** 独立过段并单独计入 Vibro 巅峰，不计入常规五键型 |

### 🏅 ScoreV1 / ScoreV2 段位过关线与准度折算

- **常规四键型（叠 / 切 / 技 / 乱）**：按 **ScoreV1 ≥ 96.0%** 认证为该谱面段位；`92.0% ~ 96.0%` 区间按准度平滑向下折算等效希腊段位（例如 Alpha 谱打出 95% 记为 `Jack α` 低小档）；更低或中途退出仅计入当日 PC
- **面条键型（面 LN）**：按 **ScoreV2 ≥ 97.0%**（305 权重 MAX 计分）认证通过该 LN 段位；`93.0% ~ 97.0%` 自动折算等效 LN 等级；可在设置中开启「严格要求原生 ScoreV2 Mod」
- **震动键型（震 Vibro）**：独立按 **OD7 + ScoreV1 ≥ 96.0%** 认证过段，单独计入 Vibro 巅峰榜，不与常规五键型混算

### 📅 生涯日历与巅峰榜

- 每日按五种键型记录当日最佳成绩与 PC，形成可视化月历
- **4K / 6K / 7K 独立巅峰榜**：按段位与折算记录排序，看到自己的每一小步成长
- **震 · Vibro** 谱面自动识别并隔离，按 OD7 ScoreV1 独立计入 Vibro 巅峰榜，避免污染常规五键型
- 点击任意日期可查看当日详情；点击曲目可打开谱面抽屉查看难度拆解

### 🪟 原生置顶悬浮小窗（`OverlayHost.exe`）

在主界面右上角点击 **「开启置顶悬浮窗 / 关闭置顶窗」** 一键启停。原生 WPF 透明毛玻璃小窗，内存占用约 15 MB，零浏览器渲染负担：

- **选歌时**：显示当前倍速 / 原速难度与自动展开的密度曲线
- **打歌时**：自动切入游玩专注模式——120Hz 零延迟多指按键高亮、实时 KPS / 峰值 KPS、单指 ACC 与密度曲线进度游标

| 快捷键 | 功能 |
| --- | --- |
| `Ctrl + Shift + O` | 全局隐藏 / 呼出置顶窗 |
| `Ctrl + Shift + C` | 全局切换鼠标点击穿透 |
| `Ctrl + Shift + T` | 全局切换置顶状态 |

### 📥 本地历史成绩一键导入

点击右上角 **「导入历史成绩」**，程序会自动定位本机 osu! 目录，读取 `osu!.db`（谱面索引）/ `scores.db`（本地排行榜成绩）/ `Data\r\*.osr` 回放头 / `Replays` 还原往期生涯巅峰，并支持自动下载完整 `.osz` 谱面到游戏 `Songs` 目录。

<p align="center">
  <img src="docs/import-history.png" alt="本地历史成绩一键导入弹窗：osu!stable / osu!lazer 双客户端检测、恢复游戏内成绩 scores.db、找回并补下缺失谱面 .osz、重算旧成绩" width="640" />
</p>

<p align="center"><sub>本地历史成绩一键导入弹窗 · 支持恢复游戏内成绩（scores.db）与自动找回 / 补下缺失谱面（.osz）</sub></p>

**osu!lazer 专属：零依赖直读 `client.realm`**（`backend/realm_reader.py`，纯 Python 标准库）

- 直接解析 `client.realm` 的 `Score` / `RealmUser` / `Beatmap` 表，读取**玩家名、6 项判定、总分、连击、时间戳、Mods（含 DT / HT 自定义倍速）**与真实谱面信息
- 找回**从 stable 导入、没有 `.osr` 回放的旧版 Lazer 成绩**（修复大量成绩 / 玩家名缺失问题）
- 磁盘上存在对应 `.osr` 时自动挂上 `osr_path` 走精确回放 OD 重判，没有则走高斯 OD 折算兜底
- 与 `.osr` 回放按指纹 + 归一化路径双重去重，优先保留非空玩家名与 `.osr` 路径（实测 1,110 / 1,110 与 860 / 860 条逐字段零误差）
- 若 osu!lazer 正在运行并锁住 `client.realm`，会在导入界面给出中文提示；建议先退出游戏再扫描

### 🩹 恢复游戏内成绩（重建 scores.db）

当 osu!stable 的 `scores.db` 被清空或损坏、导致游戏内本地排行榜消失，但 `Data\r\*.osr` 回放文件还在时，可在导入弹窗点击 **「恢复游戏内成绩 (scores.db)」**（`backend/scores_recovery.py`）：

- 先检查 osu!stable 当前**未运行**（避免退出时被游戏覆盖）
- 自动创建带时间戳的备份 `scores.db.bak.<YYYYMMDD_HHMMSS>`
- 合并现有 `scores.db` 与 `Data\r\*.osr` 中**全部有效回放头**（std / taiko / catch / mania 四种模式），去重后原子写回 `scores.db`
- 完成后重新打开 osu!stable，即可看到全部本地排行榜与回放

### 🎵 找回并自动下载以前打过的谱面

导入历史成绩后，对于「有成绩记录但本地找不到谱面文件」的图，程序可根据成绩里的谱面信息自动把谱面补回来（会按需从多个镜像站下载，默认开启）：

- **下载模式**（导入弹窗中可选择）：
  - `下载完整 .osz`（默认）：下载含音频 + 背景 + `.osu` 的完整无视频谱面包
  - `仅下载 .osu 文本`：只拉取 `.osu` 用于定级分析（约 20–50 KB），不往游戏目录写文件；之后可随时用 **「补下完整 .osz」** 升级
  - `不下载`：只导入成绩，不联网
- **osu!stable 模式**：把完整 `.osz` 按 `.osu` 内真实元数据解压到 `Songs\<sid> <Artist> - <Title>/`（并顺手修正旧版 `Unknown - 未知谱面` 文件夹名），进游戏按 F5 即可直接游玩
- **osu!lazer 模式**：把完整 `.osz` 按 `data\lazer_osz\<sid> <Artist> - <Title>.osz` 保存，点弹窗内 **「打开 Lazer .osz 目录」** 全选拖进 osu!lazer 即可批量导入
- **多镜像自动回退**：Sayobot → Nerinyan → Mino → osu.direct → Mino-Full，优先 no-video 版本，失败自动换下一个镜像
- 已存在的谱面自动跳过；之前仅缓存了 `.osu` 文本的谱面可用 **「补下完整 .osz」** 一键升级为完整谱面

### 🚀 针对音游体验的性能优化

- **只读零注入**：仅使用 `PROCESS_VM_READ | PROCESS_QUERY_INFORMATION` 只读句柄
- **游玩静默省流模式**：进入 `play` 状态自动降频至 500ms 极简采样，暂停一切后台谱面分析与界面三角动效
- **低优先级子进程 + SQLite 持久缓存**：MMA Node 计算进程运行于 `BELOW_NORMAL_PRIORITY_CLASS`，系统始终优先保障 `osu!.exe` 音频与帧率；每张谱面分析一次即落盘缓存，再次选歌耗时 `< 1 ms`

### 📈 键型实力趋势图

主界面底部提供可交互的成长曲线视图，直观回看各阶段实力突破轨迹：

<div align="center">
  <img src="docs/skill-trend.png" alt="键型实力趋势图：叠 / 切 / 技 / 乱 / 面 / 震多键型成长曲线、区间最高段位卡片与悬停成绩详情卡片" width="100%" />
</div>

<p align="center"><sub>键型实力趋势图 · 多键型叠加曲线、区间最高段位 / 提升幅度卡片、独立键数筛选与悬停谱面详情</sub></p>

- **多键型自由叠加**：支持同时叠加或单独筛选 **叠 / 切 / 技 / 乱 / 面** 与 **震（Vibro）**，上方卡片同步汇总区间最高段位、数值、活跃天数与提升幅度。
- **独立键数模式**：内置 `4K / 6K / 7K / 全部键数` 切换器，与「生涯巅峰榜」「每日状态日历」分别独立记忆、互不影响。
- **预设与精准选日期**：支持 `近30天 / 近90天 / 近半年 / 近1年 / 全部` 预设，并内置与界面同风格的日期选择弹窗（支持鼠标点击、键盘方向键、`PageUp` / `PageDown` 翻月及直接输入年月日）。
- **清晰图例与悬停卡片**：实线平滑描绘区间累计巅峰，虚线串联每日最佳，悬停任意节点即可查看当日谱面缩略图、段位、倍速、准度与谱面名称。
- **接口支持**：后端提供 `GET /api/trend?keys=4`（不传 `keys` 返回全键数汇总）。

### 🧭 统一深色玻璃工具栏 & 稳定体验

- **一致性视觉设计**：键数切换器、独立 `Vibro` 面板入口与 `活跃天数 / 生涯总时长 / 生涯总 PC` 合并采用统一深色玻璃外框（同为 `34px` 高度）与细竖线分隔，数据以粉 / 青 / 金高亮呈现，兼顾层次感与可读性。
- **切换零抖动**：日历格子固定显示当日总 PC，筛选单一键数时网格不发生跳动，对应键数的详细局数仍可在悬停提示与日历下方小记中查看。
- **更干净的本地服务**：禁用 HTML 页面缓存以保证更新后即时生效，并自动忽略浏览器刷新/关闭窗口触发的无害断连日志（`ConnectionAbortedError` / `ConnectionResetError` / `BrokenPipeError`）。

### 🔄 检查 GitHub 最新 Release 版本

- 界面右上角显示当前版本号（如 `v1.0.4`），启动后会静默检查一次 GitHub 最新 Release；也可点击版本号随时打开更新面板重新检查
- 自动对比当前版本与最新 Release 标签：已是最新时提示「当前已是最新 Release 版本」；发现新版本时按钮高亮，面板内展示更新说明、安装包名称 / 体积与 **一键本地更新** 入口
- **一键本地更新**：无需打开浏览器手动下载 ZIP，点击「一键本地更新到 vX」即可由本地后端自动完成安装并重启服务（页面会自动刷新到新版本）：
  - Release 分享版（无 `.git` 目录）：下载 Release ZIP 到临时目录，校验版本后仅替换程序文件（`serve.py`、`backend/`、`dist/`、`vendor/`、`offsets/`、`overlay/` 等），**不会触碰 `data/` 个人数据与 `overlay/overlay_pos.json`**，随后自动重启本地服务
  - Git 仓库版（存在 `.git` 目录）：在 `main` 分支工作区干净时通过 `git fetch` + `git merge --ff-only` 快进拉取，再自动重启本地服务；若工作区有未提交修改会提示先提交/暂存（不会强制覆盖本地改动）
  - 更新进度通过 `GET /api/update/apply/status` 轮询展示（下载中 / 安装中 / 服务重启中），失败时保留原程序并给出中文原因；仍保留「浏览器下载」与 Releases 页面入口作为备用
- 后端 `GET /api/update/check` 调用 GitHub 公共 Releases API（带 10 分钟缓存与超时保护），断网或失败时给出中文提示，不影响其他本地功能；`POST /api/update/apply` 用于触发本地更新

## 🚀 快速开始

### 环境要求

- Windows 10 / 11 x64
- [Python 3.10+](https://www.python.org/downloads/)（安装时勾选 *Add Python to PATH*）
- [Node.js 18+](https://nodejs.org/)（用于运行 MMA 难度分析引擎）
- 本机已安装 osu!stable 或 osu!lazer（可选安装 tosu，用于复用其数据源）

### 方式一：下载 Release 压缩包（推荐）

1. 前往本仓库的 **Releases** 页面，下载最新版 `ManiaSkillCalendar-v1.0.4-clean.zip`（解压后目录名为 `Mania生涯日历`）
2. 解压到任意目录（请勿在压缩包内直接双击运行）
3. 双击 **`启动Mania生涯日历.bat`**
4. 程序会自动启动本地服务并在独立应用窗口中打开界面（默认 `http://127.0.0.1:8788`）

> 压缩包为纯净版：不包含任何个人战绩、谱面缓存或窗口配置，首次启动会在程序目录自动创建全新的 `data/` 数据库。

### 方式二：从源码运行

```powershell
# 1. 克隆仓库
git clone https://github.com/Cir-Vampire/mania-skill-calendar.git
cd mania-skill-calendar

# 2. 构建前端（仓库已包含预构建的 dist/，可跳过；修改前端后需重新构建）
npm install
npm run build

# 3. 启动
py serve.py
```

也可以直接双击仓库根目录的 `启动Mania生涯日历.bat`。

### 方式三：二次开发（热更新）

```powershell
# 终端 A：启动后端（8788 端口）
py serve.py

# 终端 B：启动 Vite 开发服务器（5175 端口，/api 反向代理到 8788）
npm run dev
```

## 🧠 工作原理

```text
┌─────────────────────────┐
│  osu!stable / lazer     │  （或 tosu: 127.0.0.1:24050）
│  进程内存（只读）         │
└───────────┬─────────────┘
            │ 只读读取状态 / 谱面 / 成绩
            ▼
┌─────────────────────────┐      ┌──────────────────────────┐
│  backend/osu_reader.py  │─────▶│  backend/analyzer_worker │
│  偏移表匹配 · 状态解析    │      │  Node 常驻进程 (低优先级)  │
└───────────┬─────────────┘      │  vendor/mma 全套分析管线   │
            │                    └────────────┬─────────────┘
            ▼                                 │ SR / 段位 / 键型 / MSD
┌─────────────────────────┐                   │
│  tracker_service.py     │◀──────────────────┘
│  段位评估 · 日历归档      │
└───────────┬─────────────┘
            │
   ┌────────┴─────────┐
   ▼                  ▼
SQLite data/      HTTP API (8788) ──▶ React 前端 (dist/)
                  + WPF 置顶悬浮窗 (overlay/OverlayHost.exe)
```

## 📁 项目结构

```text
mania-skill-calendar/
├── 启动Mania生涯日历.bat      # Windows 一键启动器
├── 打包Lazer成绩调试包.bat    # 一键打包 osu!lazer 调试数据（反馈 Bug 用）
├── serve.py                   # 本地 HTTP 服务 + 悬浮窗进程管理
├── pack_lazer_scores.py       # osu!lazer 成绩 / client.realm 精简打包脚本（零依赖）
├── backend/                   # Python 后端
│   ├── tracker_service.py     #   核心追踪服务（状态机、分析调度、日历写入）
│   ├── osu_reader.py          #   osu!stable / lazer 只读内存读取（移植自 MMA）
│   ├── osu_importer.py        #   本地历史成绩导入（osu!.db / scores.db / 回放 / client.realm）
│   ├── realm_reader.py        #   osu!lazer client.realm 纯标准库只读解析器
│   ├── scores_recovery.py     #   从 Data\r 回放恢复/重建 osu!stable scores.db
│   ├── skill_rating.py        #   五键型 + Vibro 段位认证与准度折算
│   ├── version.py             #   当前版本号与 GitHub Release 检查
│   ├── od_recalc.py           #   OD 归一化准确率计算
│   ├── db.py                  #   SQLite 持久化（plays / daily_stats / analysis_cache / settings）
│   ├── analyzer_worker.mjs    #   MMA 管线的 Node 常驻分析进程
│   └── thumb_cache.py         #   谱面封面缩略图缓存
├── src/                       # React + TypeScript 前端
│   └── components/            #   CalendarPanel / DayInspector / CareerPeaksRow / SkillTrendSection / DatePickerPopover 等
├── public/                    # 图标、字体、manifest
├── dist/                      # 预构建前端产物（随仓库分发）
├── docs/screenshot.png        # 界面预览截图
├── docs/import-history.png    # 本地历史成绩导入弹窗截图
├── docs/skill-trend.png       # 键型实力趋势图截图
├── overlay/                   # 原生 WPF 置顶悬浮窗（C# 源码 + 预编译 exe）
├── vendor/mma/                # 内置 MMA 难度 / 键型分析引擎（MIT）
├── offsets/                   # osu!stable / lazer 内存偏移表
├── package_clean_release.py   # 生成纯净分享 ZIP 的打包脚本
├── THIRD_PARTY_NOTICES.md     # 第三方代码与组件来源声明
└── package.json / vite.config.ts / tsconfig.json
```

## 📝 更新日志

### v1.0.4（2027-01-02）

**新增功能**

- 📈 **键型实力趋势图**：主界面底部新增交互式成长曲线，支持叠加 / 单独查看 **叠 / 切 / 技 / 乱 / 面**（含 **震 · Vibro**）多键型曲线，自动展示区间最高段位、数值、突破天数与提升幅度
  - **独立键数筛选**：右上角可独立切换 `4K / 6K / 7K / 全部键数`，与上方巅峰榜和日历互不干扰并分别记忆
  - **灵活时间与主题化日期选择器**：支持 `近30天 / 近90天 / 近半年 / 近1年 / 全部` 预设与自定义起止日期；日期弹窗支持鼠标点击、键盘方向键 / `PageUp` / `PageDown` 与直接输入数字
  - **高可读图表与悬停详情**：实线展示区间累计巅峰（平滑过渡），虚线连接每日最佳，悬停任意节点可查看谱面缩略图、段位、倍速、准度与谱面名
  - 后端新增 `GET /api/trend` 接口
- 🗄️ **osu!lazer `client.realm` 零依赖直读**（`backend/realm_reader.py`）：纯 Python 标准库解析 `client.realm`，找回从 stable 导入但缺少 `.osr` 回放文件的历史成绩与真实玩家名，并与 `.osr` 文件自动去重关联
- ⬆️ **应用内一键本地更新** & **适配 osu!lazer 2026.1231**（含随包内置偏移表）

**界面与排版优化**

- 🎨 **统一巅峰榜工具栏视觉风格**：键数切换器、`Vibro` 入口与右侧 `活跃天数 / 生涯总时长 / 生涯总 PC` 统计组统一为相同高度（`34px`）的深色玻璃外框并加入细竖线分隔，消除亮暗边框造成的视觉大小错觉，同时保留关键数据的粉 / 青 / 金高亮显示
- 📅 **日历格防抖动**：日历单元格右下角统一固定显示当日总 PC（不随键数筛选变长换行），切换 `4K / 6K / 7K / 全部` 时界面不再跳动；悬停提示与下方猫娘小记仍保留对应键数的单独 PC
- 📈 **趋势图视觉精简**：标题简化为「键型实力趋势图」并去掉顶部渐变分割线；优化绘图区左右留白，使左侧 y 轴标签与右侧曲线终点视觉对称居中
- 🗓️ **日期选择器细节打磨**：修复选中日期按钮四周渐变边框彩边与悬停发灰问题；外层胶囊、高亮框与下拉弹窗左右边线三线完全对齐

**修复与稳定性**

- 🐛 **消除控制台 `[WinError 10053]` 刷屏**：静默处理浏览器刷新 / 关闭窗口导致的 `ConnectionAbortedError` / `ConnectionResetError` / `BrokenPipeError` 断连异常
- 🛡️ **避免前端旧缓存**：为 `/` 与 `*.html` 响应补充 `Cache-Control: no-store`，防止 Edge `--app=` 独立窗口停留在旧版前端包

### v1.0.3（2027-01-02）

**osu!lazer 2026.1231 更新适配修复（重点）**

- 🆕 **新增 lazer 2026.1231 偏移表**：新增 `offsets/lazer/2026.1231.0.0__10.0.16__x64.json`（runtime 10.0.16 x64），含 `score_hash` 字段，回放暂停时间点功能可用；已写入 `offsets/manifest.json`（revision `20261231`）
- 🐛 **修复内置新偏移表被旧表遮蔽**：此前优先读取 `%APPDATA%\ManiaMapAnalyser\offsets\lazer` 中的残留旧表，导致 lazer 更新后仍用旧版类型定义解析界面 RID、读取失败；现改为**发行包内置表优先**，并按版本去重，同一版本只保留首次命中的表
- 🐛 **修复游戏版本识别与偏移表匹配**：`osu!.exe` 是 apphost，PE 版本号恒为 `0.0.0.0`，无法用于匹配；现改为读取同目录 `osu.Game.dll` 的 PE `FileVersion` 作为当前游戏版本，优先精确匹配当前版本偏移表，其次选择最接近的旧版本，避免错误使用较新/无关版本的表
- 📝 `offsets/README.md` 的回放暂停说明补充 2026.1231 版本

**其他更新**

- 🔄 包含此前提交的 GitHub Release 版本检查（界面右上角版本按钮 / `GET /api/update/check`，v1.0.2 发行包中尚未包含）

### v1.0.2（2027-01-02）

**osu!lazer 导入修复（重点）**

- 🆕 **纯 Python 标准库直读 `client.realm`**：新增 [`backend/realm_reader.py`](backend/realm_reader.py)，零第三方依赖解析 Realm Core T-DB，按表头 `spec` 元数据动态解析列，修正外键 `Link = ObjKey + 1` 规则；完整读取 `Score` / `Ruleset` / `RealmUser` / `Beatmap` / `BeatmapMetadata`（玩家名、6 项判定、总分、连击、时间戳、Mods JSON 含 DT / HT 自定义倍速、缺失谱面的真实标题 / 曲师 / 难度名 / MD5）
- 🔄 **找回旧版 Lazer 成绩**：此前 Lazer 模式只扫描 `files/` 与 `exports/` 中的 `.osr` 回放，导致从 stable 导入、没有回放文件的旧版成绩（以及部分原生成绩）完全看不到；现在自动合并 `client.realm` 中的 mania 成绩，并用 `lazer_files_index.json` 的 SHA-256 → MD5 映射补全谱面标识
- 🧹 **增强去重**：按指纹 + 归一化 `osr_path` 合并记录，优先保留 `.osr` 路径、非空玩家名、真实 MD5 与自定义倍速（`rate_override`），避免同一成绩重复入库
- 🖥️ **导入界面提示**：扫描标签栏显示 `client.realm 旧版成绩 N 条`，异常横幅显示 `client.realm` 解析错误（如游戏运行时锁库的中文提示）
- 🧪 实测：朋友包 `1,110 / 1,110`、本机 `860 / 860` 条与 `.osr` 逐字段零误差；端到端扫描 8,346 条 mania 成绩（legacy 7,225 + native 1,121），`osr_path` 保留 1,110 条且 0 重复；本机 860 条全部匹配

**其他更新**

- 🔄 **新增 GitHub Release 版本检查**：右上角版本按钮可检查当前是否为 GitHub 最新 Release 版本，启动时自动静默检查一次；发现新版本时高亮提示并展示更新说明与下载入口（`backend/version.py` + `GET /api/update/check`）
- 🖼️ **README 新增导入弹窗截图**：在「本地历史成绩一键导入」章节展示恢复游戏内成绩（scores.db）与找回 / 补下缺失谱面（.osz）入口

**新增排查工具**

- 🛠️ 新增 **`打包Lazer成绩调试包.bat`** 与 [`pack_lazer_scores.py`](pack_lazer_scores.py)：一键把朋友的 osu!lazer 数据打包成几十 MB 的精简调试包（`client.realm` + 脱敏 `game.ini.sanitized` + `exports/` 与 `files/` 中的 mania `.osr` 回放 + `summary.json` 统计），用于反馈导入 Bug。自动跳过皮肤、歌曲音频、背景、视频、日志、`online.db` 与所有登录凭证（不会复制 `Token`、`.auth_startup`、`AuthNative.dll`）

### v1.0.1（2027-01-01）

**Bug 修复**

- 🐛 **修复极端红线谱面导致分析线程卡死**：`vendor/mma/rework/sunnyWindowAlgorithm.js` 对 `beatLength = 1E-50` 之类的整活红线会陷入浮点精度死循环（如 `Shiawase ni nareru kakushi komando ga aru rashii [Madness]`）；现过滤非有限 / `0` / 极端红线（`< 10 ms` 或 `> 60 s`）并回退到安全分块，同时加入区间钳制、最小前进步长与 `MAX_BLOCKS` 上限（该谱面分析从无限卡死降为约 39 ms）
- ⏱️ **分析进程增加超时与自恢复**：`backend/tracker_service.py` 的 `NodeAnalyzerBridge` 新增独立读取线程、**15 秒单曲超时**、非 JSON 杂行跳过，超时或崩溃后自动强杀并重启 Node 子进程
- 🛡️ **导入流程容错**：`backend/osu_importer.py` 单曲分析超时 / 报错时计入 `failed` 并记录 `last_error`，并补全 `_run_reanalyze_missing` 漏传的 `cancel_event`
- 👤 **修复 osu!lazer 用户名识别**：
  - `_detect_cfg_username()` 兼容读取 Lazer `game.ini` 的 `Username`
  - 未登录时不再把回放最多的玩家误标为「本机 osu! 账号」，默认保持 `全部玩家`
  - 从 `lazer_files_index.json` 缓存命中的 `.osr` 正确恢复 `osr_path`（实测 860 / 860），恢复 Lazer 回放精确 OD 重判
  - Lazer 导入来源标记改为 `lazer-import`；导入弹窗手动切换目录后自动重置失效的 `playerFilter`，空用户名回放统一归并为 `Unknown / 无用户名`

### v1.0.0（2027-01-01）

- 🎉 首个公开发布版本：双倍速难度看板、五键型每日状态日历、4K / 6K / 7K 巅峰榜、原生 WPF 置顶悬浮窗、历史成绩导入

## 🐞 遇到问题？一键打包 osu!lazer 调试数据

如果导入 osu!lazer 成绩时出现玩家名缺失、成绩条数不对、谱面读不到等问题，可以让对方运行仓库 / 压缩包内的 **`打包Lazer成绩调试包.bat`**，把排查所需的最小数据打包发回：

1. **先完全退出 osu!lazer**（避免 `client.realm` 正在写入导致损坏或被锁）
2. 双击 `打包Lazer成绩调试包.bat`（或 `python pack_lazer_scores.py "E:\lazer"`），按提示确认目录，可选是否附带 `.osu` 谱面文本
3. 同目录会生成 `lazer_scores_min_<时间戳>.zip`，把它发给我即可定位问题

打包内容仅包括：`client.realm`、脱敏后的 `game.ini.sanitized`（只保留 `Username` / `Version` / `Ruleset` / `ReleaseStream` / `SaveUsername`，**不会包含 `Token` 等登录凭证**）、`exports/` 与 `files/` 中的 mania `.osr` 回放（可选 `.osu` 谱面文本）以及一份 `summary.json` 统计。**不会**复制皮肤、歌曲音频、背景图、视频、`logs/`、`online.db`、`.auth_startup`、`AuthNative.dll` 等大文件或敏感文件。

> 注意：调试包里仍包含 `client.realm`（有玩家名与成绩记录）和回放文件，请只发给可信的人；排查完成后可将其删除。

## 🔐 隐私与安全

- 所有个人数据仅保存在本机 `data/`（已加入 `.gitignore`），本仓库与 Release 压缩包均不包含任何个人战绩、谱面缓存、账号信息或窗口位置配置
- 程序不联网上传任何数据；网络访问仅用于：下载缺失谱面的 `.osz`、检查 GitHub 最新 Release（GET 公共 API）、一键本地更新时下载 Release ZIP 或 `git fetch`、读取本地 `127.0.0.1` 服务
- 对 osu! 进程仅做只读内存读取，不注入、不修改内存、不伪造输入
- 调试打包工具 `pack_lazer_scores.py` 仅在本地生成压缩包，不联网；`game.ini` 只导出白名单字段并剔除 `Token`

## 🙏 鸣谢与第三方声明

> **重要声明：本项目的核心思路与大量代码引用 / 移植自开源项目 [`LeoBlackMT/osumania_map_analyser`](https://github.com/LeoBlackMT/osumania_map_analyser)（MMA）。** 没有上游作者的开源工作，就没有这个项目。完整声明见 [`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md)。

- **[LeoBlackMT/osumania_map_analyser](https://github.com/LeoBlackMT/osumania_map_analyser)**（MIT，Copyright (c) 2026 Leo_Black）
  - `vendor/mma/` 整目录拷贝自 MMA 的难度与键型分析引擎，保留其 [`LICENSE`](vendor/mma/LICENSE) 与 `parser/vendor/simfile-parser/NOTICE.md`
  - `backend/analyzer_worker.mjs` 封装并调用 MMA 的 `runAnalysisPipeline` 与各估计器
  - `backend/osu_reader.py` 的只读内存读取架构移植自 MMA 的 Rust `desktop/src/osu/` 模块
  - `offsets/` 偏移表体系来自 MMA 桌面壳（`mma-shell`），保留原说明文档
- **Etterna / MinaCalc**：`vendor/mma/ett/versions/` 中的 MSD 计算模型移植（minaclac 0.68.0-Unofficial ~ 0.75.0）
- **Companella / ONNX Runtime Web**、**Interlude**、**simfile-parser**，以及 Roxy / Azusa / Sunny / Polaris / Daniel / XDC1 / Proj7k / Rework / LaneAcc 等估计器实现（随 MMA 引入，遵循各自上游许可证）
- **osu! / osu!lazer**：界面视觉风格与 Torus 字体来源；Outfit、Space Grotesk 字体来自 Google Fonts（SIL OFL 1.1）
- **React / Vite / Lucide Icons / TypeScript** 等前端开源依赖

本项目是独立衍生应用，与上述项目的作者及 ppy Pty Ltd / osu! 官方均无隶属或背书关系。

## ⚠️ 免责声明

本项目为非官方、非营利的社区爱好者工具，仅供个人练习与数据统计使用。程序不提供任何作弊、自动游玩或影响对局公平性的功能。使用本工具产生的任何后果由使用者自行承担。

## 📄 许可证

本项目自有代码基于 [MIT License](LICENSE) 开源。**第三方组件与引用 / 移植的代码（尤其是 `vendor/mma/` 及其衍生部分）不适用本项目许可证，一律遵循其上游许可证**，详见 [`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md) 与 [`vendor/mma/LICENSE`](vendor/mma/LICENSE)。

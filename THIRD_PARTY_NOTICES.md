# 第三方组件与代码来源声明（Third-Party Notices）

本项目并非从零实现全部算法与游戏数据读取逻辑。**相当一部分核心代码直接引用或移植自开源项目 `LeoBlackMT/osumania_map_analyser`（MMA）及其相关组件**，在此明确致谢并声明来源。各上游组件仍适用其原始许可证；如本文件与上游许可证存在冲突，以上游许可证为准。

## 1. LeoBlackMT/osumania_map_analyser（MMA）

- 上游仓库：<https://github.com/LeoBlackMT/osumania_map_analyser>
- 许可证：MIT License（见 [`vendor/mma/LICENSE`](vendor/mma/LICENSE)，Copyright (c) 2026 Leo_Black）
- 本项目的引用方式：

| 位置 | 来源与说明 |
| --- | --- |
| `vendor/mma/` | **整目录拷贝**自 MMA 的难度 / 键型分析引擎（`parser`、`patterns`、`estimator`、`ett`、`interlude`、`laneAcc`、`pipeline`、`rework`），保留上游 `LICENSE` 与 `parser/vendor/simfile-parser/NOTICE.md` |
| `vendor/config.js` | 源自 MMA 的默认配置（估计器列表、星数配色、vibro 关键词等） |
| `backend/analyzer_worker.mjs` | 封装 MMA 的 `runAnalysisPipeline` 及相关估计器，提供常驻 Node 分析进程与 LRU 缓存；其中的键型分类、希腊段位映射、Sunny / Azusa / Roxy / Mixed / XDC1 / Companella 等判定逻辑均调用或衍生自 MMA |
| `backend/osu_reader.py` | 内存读取架构**移植自 MMA 的 Rust `desktop/src/osu/` 模块**（osu!stable / osu!lazer 进程读取、偏移表匹配、谱面与成绩解析），并改写为 Python 实现 |
| `offsets/` | 内存偏移表与说明文档来自 MMA 桌面壳（`mma-shell`）体系，保留原 `offsets/README.md`；表文件受 `.gitattributes` 的 `-text` 保护以保持 LF 字节与签名一致 |
| `backend/osu_importer.py`、`backend/skill_rating.py`、`backend/tracker_service.py` 等 | 在 MMA 思路与数据结构基础上的二次开发（本地历史成绩导入、五键型段位评估、日历与巅峰榜等） |

> 本项目为 MMA 的**独立衍生应用**，与 `LeoBlackMT/osumania_map_analyser` 原作者无隶属或背书关系；如上游作者有异议，可通过 Issue 联系调整。

## 2. 随 MMA 引入的上游算法组件

`vendor/mma/` 内部还包含（或移植了）以下开源项目的算法/代码，均按其上游许可证分发：

- **Etterna / MinaCalc**（`vendor/mma/ett/versions/minaclac-*.js`）：Etterna 难度计算模型（MSD）的 JavaScript 移植版本（0.68.0-Unofficial ~ 0.75.0）。
- **Companella**（`vendor/mma/estimator/companella*`）：含 ONNX Runtime Web（`ort/`）推理组件。
- **Interlude**（`vendor/mma/interlude/`）：难度评估算法。
- **Roxy / Azusa / Sunny / Polaris / Daniel / XDC1 / Proj7k / Rework / LaneAcc** 等估计器与指标实现（`vendor/mma/estimator/`、`vendor/mma/laneAcc/`、`vendor/mma/rework/`）。
- **simfile-parser**（`vendor/mma/parser/vendor/simfile-parser/`）：见其随附的 `NOTICE.md`。

上述组件的具体版权与许可证以上游仓库及其随附文件为准。

## 3. 其他第三方资源

- **osu! / osu!lazer**：界面视觉风格参考 osu!lazer；`public/fonts/Torus-*.otf` 为 osu!lazer 使用的 Torus 字体，版权归其原作者 / ppy 所有。
- **Outfit、Space Grotesk** 字体：来自 Google Fonts，遵循 SIL Open Font License 1.1。
- **React、Vite、Lucide Icons、TypeScript**：前端依赖，遵循各自 MIT / ISC 许可证。

## 4. 非官方声明

本项目是**非官方、非营利的社区爱好者工具**，与 ppy Pty Ltd 及 osu! 官方无任何关联。程序仅以只读方式（`PROCESS_VM_READ | PROCESS_QUERY_INFORMATION`）读取本机 osu! 进程状态用于个人练习统计，不修改游戏内存、不注入、不提供任何作弊或影响对局公平性的功能。

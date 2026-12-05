# BiliKTV 工程架构与发布指南

本文档说明重构后的 BiliKTV 领域模块划分、前后端边界契约以及自动化构建与发布流程。

## 1. 系统分层概览

```mermaid
flowchart TB
  subgraph Web["Web Studio & 手机来宾点歌台 (web/src)"]
    App["App.tsx 统一壳层 (SSE 实时状态 + 预检)"]
    Lib["features/library (曲库 + QuickCreateCard)"]
    Studio["features/studio (四步工作台: 混音 / 歌词 / 练唱和弦 / 导出)"]
    Room["features/room (PartyRoom 欢唱房 + 双屏/DLNA + 扫码点歌)"]
    Settings["features/settings (分类设置 + AI 模型中心)"]
    App --> Lib & Studio & Room & Settings
  end

  subgraph API["HTTP / SSE 边界层 (biliktv/api)"]
    Schemas["schemas.py (Pydantic 输入校验)"]
    Routes["routes_{workspace,production,harmony,room,system}.py"]
    Schemas --> Routes
  end

  subgraph Core["领域服务层 (biliktv/*)"]
    StudioCore["core/ (Studio 编排、RecordStore、ProjectSummaryCache、EventBus、Models)"]
    Media["media/ (Bilibili Bridge、音轨分离、混音渲染、角色声纹)"]
    Lyrics["lyrics/ (ASS/LRC/SRT 时间轴、Whisper 转写、强制对齐、注音)"]
    Harmony["harmony/ (HarmonyService、频谱和弦解析、节拍结构、人工校正)"]
    Party["room/ (多人点歌队列、第二屏/OBS 输出令牌、DLNA 投屏)"]
    StudioCore --> Media & Lyrics & Harmony & Party
  end

  Web -- "REST + /api/events SSE" --> API --> Core
```

## 2. 后端深模块组织 (`biliktv/`)

后端按领域拆分为 6 个内聚子包，遵循“**在 HTTP 与持久化入口做一次严格校验，内部模块信任类型契约**”的原则：

| 子包 | 核心模块 | 职责边界 |
| --- | --- | --- |
| `biliktv/core` | `config.py`, `store.py`, `studio.py`, `models.py`, `events.py`, `preferences.py`, `system.py` | 统一路径与子进程隔离（`PYTHONNOUSERSITE=1`、`-s -B -X utf8`）、SQLite `RecordStore`、基于文件 `stat` 的 `ProjectSummaryCache`、内存 `EventBus`（驱动 SSE）、AI 模型校验下载与可恢复存储清理。 |
| `biliktv/api` | `app.py`, `context.py`, `schemas.py`, `routes_*.py` | FastAPI 应用工厂、Bearer Token / 同源安全中间件、Pydantic 请求模型、按领域拆分的路由与局域网 IPv4 自动探测（`--lan`）。 |
| `biliktv/media` | `links.py`, `sources.py`, `credentials.py`, `separate.py`, `pipeline.py`, `production.py`, `recordings.py`, `singers.py` | B 站链接解析与 .NET `BiliKtv.Bridge` 进程调用、UVR / BS-Roformer 人声分离、Rubber Band / FFmpeg 升降调变速混音、DAW 分轨包生成与练习录音音高分析。 |
| `biliktv/lyrics` | `subtitles.py`, `timing.py`, `transcribe.py`, `alignment.py`, `kana_check.py`, `lyric_sources.py`, `lyrics_api.py` | 歌词工程 schema 校验、ASS/SRT/LRC 生成、注音解析、Whisper 转写、`stable-ts` 逐词强制对齐与可选在线歌词检索。 |
| `biliktv/harmony` | `service.py`, `analyzer.py`, `harmony_structure.py`, `corrections.py`, `external.py`, `report.py` | `HarmonyService` 统一封装和弦分析任务、内置十二音级频谱和弦估计、外部独立虚拟环境和弦 worker 协议与歌曲分析包导出。 |
| `biliktv/room` | `party.py`, `output.py`, `casting.py` | 多人共享点歌队列与手机来宾会话、第二屏与 OBS 透明字幕只读会话、UPnP / DLNA 与包厢扫码投屏。 |

## 3. 前端零教程交互架构 (`web/src/`)

前端收敛为 **3+1 主导航**，消除旧版多处重复跳转与手动两阶段保存：

1. **曲库与添加歌曲 (`features/library/`)**：顶部内嵌可折叠 `QuickCreateCard`（粘贴 B 站链接自动识别、直观卡片式选择伴奏分离与歌词来源，默认采用本地 AI 自动听写打轴，未配置 API Key 时绝不静默默认联网搜词）。曲库卡片聚焦「去欢唱」与「制作工作台」两个主动作。
2. **歌曲制作工作台 (`features/studio/`)**：围绕单首歌曲提供 4 个清晰步骤页签，统一具备 **900ms 防抖自动保存** 与内存级 `Ctrl+Z` / `Ctrl+Y` 撤销栈：
   - **音轨与混音 (`MixWorkbench`)**：实时多轨静音/独奏/增益、升降调与变速滑块、20 秒变调试听、结构化排练段落标记表（替代手写正则文本）。
   - **歌词与时间轴 (`LyricsWorkbench`)**：后台任务非阻塞播放试听、点击词块可视化添加假名/拼音注音（无需手写 `{文字|读音}`）、**「听歌按键打轴」模式**（空格键实时打点）、逐字色块微调与多声部缩放总览。
   - **练唱与和弦 (`PracticeHarmonyWorkbench`)**：A-B 循环慢速跟唱、麦克风清唱音准曲线对比、和弦级数解析与听辨校对。
   - **导出与成片 (`ExportWorkbench`)**：四选一卡片导出 MP4（可选烧录字幕）、24-bit WAV、DAW 分轨 ZIP 或完整可迁移工程 ZIP。
3. **KTV 欢唱房 (`features/room/PartyRoom.tsx`)**：沉浸式点歌舞台、每位演唱者独立升降调与伴唱预设、免装 App 手机浏览器扫码点歌台、双屏/OBS 与包厢 DLNA 投屏。
4. **设置与 AI 模型 (`features/settings/SettingsView.tsx`)**：按「本地 AI 模型」「账号与在线搜词」「默认创作与画面」「存储、网络与诊断」四页签组织。

## 4. 依赖管理与自动化发布流水线

### 4.1 单一事实源与平台锁文件
- `pyproject.toml` 为唯一版本与直接依赖声明源（同步校验 `biliktv/_version.py` 与 `web/package.json`）。
- 仓库仅维护 4 份纯净生产锁文件（剔除 `pytest`、`httpx`、`pefile` 等开发/构建期依赖）：
  - `requirements-core.lock`：跨平台核心媒体与 Web 服务锁文件（不含 AI 推理框架）。
  - `requirements-win.lock`：Windows x64 完整 AI + Web 生产锁文件。
  - `requirements-linux.lock`：Linux x64 完整 AI + Web 生产锁文件。
  - `requirements-macos.lock`：macOS 14+ ARM64 完整 AI + Web 生产锁文件。

### 4.2 统一打包入口 (`scripts/build_studio.py`)
```bash
# 轻量源码工作包（含已构建前端与自包含 .NET Bridge，Python 环境由目标机 uv 安装）
python scripts/build_studio.py --rid win-x64 --profile source --output-dir dist/source

# 核心免安装便携包（内置独立 Python 3.12 + FFmpeg + 核心依赖）
python scripts/build_studio.py --rid win-x64 --profile core --output-dir dist/core

# 完整 AI 免安装运行包（内置 Python 3.12 + PyTorch/Whisper/UVR 运行库 + PE 原生 DLL 审计 + 自动 <2 GiB 分卷）
python scripts/build_studio.py --rid win-x64 --profile runtime --clean-unsplit --output-dir dist/release
```

### 4.3 CI 与 Tag 发布工作流 (`.github/workflows/`)
- **`ci.yml`（Push / PR）**：校验三处版本号一致 -> 运行前端 Vitest 与生产构建 -> 运行 .NET 安全测试 -> 在 Windows / Linux / macOS 矩阵运行**全量** `pytest tests` -> 构建三平台轻量 `--profile source` 包验证打包链路。
- **`release.yml`（推送 `v*` Tag 或手动触发）**：全量测试门禁且校验 Tag 与版本号严格匹配 -> 原生构建 `win-x64` (`runtime`)、`osx-arm64` (`runtime`)、`linux-x64` (`source`) -> 在含空格与中文路径下执行解压及 `/api/health` 真机启动冒烟测试 -> 汇总 `SHA256SUMS.txt` 并自动发布到 GitHub Releases。

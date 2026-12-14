# tiny-ktv 工程架构与发布指南

本文档说明 tiny-ktv 的领域模块划分、可插拔媒体下载源（Provider）边界契约、前端模块组织以及自动化构建与发布流程。

## 1. 系统分层概览

```mermaid
flowchart TB
  subgraph Web["Web Studio & 手机来宾点歌台 (web/src)"]
    App["App.tsx 统一壳层 (三项主导航 + SSE 实时状态 + 预检)"]
    Lib["features/library (我的曲库 + QuickCreateCard)"]
    Studio["features/studio (三模块工作台: 伴奏与混音 / 歌词与打轴 / 和弦谱面 + 右上角导出弹窗)"]
    Room["features/room (PartyRoom 欢唱房 + 双屏/DLNA + 扫码点歌)"]
    Settings["features/settings (分类设置 + Provider 授权 + AI 模型中心)"]
    App --> Lib & Studio & Room & Settings
  end

  subgraph API["HTTP / SSE 边界层 (biliktv/api)"]
    Schemas["schemas.py (Pydantic 输入校验)"]
    Routes["routes_{workspace,production,harmony,room,system}.py"]
    Schemas --> Routes
  end

  subgraph Core["领域服务层 (biliktv/*)"]
    StudioCore["core/ (Studio 编排、RecordStore、Credentials、EventBus、Models)"]
    Sources["media/sources.py (MediaSourceProvider / SourceRegistry 抽象边界)"]
    Downkyi["media/downkyi.py (DownkyiProvider / .NET Bridge 隔离适配器)"]
    YouTube["media/youtube.py (YouTubeProvider / yt-dlp)"]
    Media["media/ (音轨分离、混音渲染、角色声纹、成片流水线)"]
    Lyrics["lyrics/ (subtitles / alignment / lyrics_api 三模块内聚)"]
    Harmony["harmony/ (HarmonyService、频谱和弦、节拍结构与外部 venv workers)"]
    Party["room/ (多人点歌队列、第二屏/OBS 输出令牌、DLNA 投屏)"]
    StudioCore --> Sources & Media & Lyrics & Harmony & Party
    Sources -. "可替换插件边界" .-> Downkyi & YouTube
  end

  Web -- "REST + /api/events SSE" --> API --> Core
```

## 2. 可插拔媒体下载源契约 (`MediaSourceProvider`)

本地音视频由 `LocalSource` 直接读取。在线导入时，`SourceRegistry` 按链接选择 `YouTubeProvider`（YouTube）或 `DownkyiProvider`（哔哩哔哩），两个源共用解析、制作和取消流程。

1. **故障隔离与离线降级**：
   - 当 `.NET Bridge` 缺失、启动失败或上游接口失效时，`DownkyiProvider.is_available()` 返回 `False`（或运行时抛出 `SourceProviderError` / `BridgeError`，由 API 层统一映射为清晰的 `503` 提示，不触发未知 `500` 告警）。
   - YouTube 源只把校验后的单个视频 ID 拼成标准链接。解析时仅读取元数据；制作时通过独立的 yt-dlp 子进程下载，优先选择 H.264 视频和 M4A 音频，用 FFmpeg 合并为工程用的 MP4。yt-dlp、yt-dlp-ejs 与 Deno 由锁文件统一安装。缺少依赖时仅禁用该源。
   - 本地音视频上传（`/api/uploads`）、16 秒离线示例曲生成（`/api/examples`）、伴奏分离、混音变调、Whisper 转写与强制对齐、和弦分析、KTV 欢唱房及便携打包（支持 `--without-downkyi`）均不依赖 `Downkyi`，可独立完整运行。
2. **标准 Provider 接口 (`biliktv/media/sources.py`)**：
   - `descriptor()` 提供 `id`、`name`、`platform`、`available`、`auth` 和 `placeholder`，通过 `/api/capabilities` 与 `/api/providers` 动态下发至前端，自动驱动链接输入框占位符、状态徽章及设置页扫码授权面板。
   - `is_available() -> bool`：探测运行依赖是否就绪。
   - `matches(text: str) -> bool`：判断用户输入（URL、短链或平台编号）是否由当前 Provider 处理。
   - `resolve(text: str) -> dict`：解析曲目元数据与分 P 列表。
   - `open_session(link) -> SourceSession`：每次生成任务创建独立可取消会话（`acquire(directory, page)`、`close()`），任务取消时由 `Studio` 自动终止底层子进程或网络连接。
   - `account_status()` / `start_login()` / `poll_login(qrcode_key)` / `logout()`：可选的平台账号扫码鉴权接口，通过 `/api/providers/{provider_id}/account*` 暴露（`/api/account*` 保留为首个支持鉴权 Provider 的向后兼容别名），轮询状态统一归一化为 `authenticated | expired | scanned | pending`。
3. **替换或新增下载源**：
   - 只需新增一个实现 `MediaSourceProvider` 的模块并在 `default_providers()`（或 `Studio(sources=SourceRegistry([...]))`）中注册，无需修改 `Studio`、`pipeline.py`、API 路由或前端组件。

## 3. 后端深模块组织 (`biliktv/`)

后端按领域收敛为 6 个内聚子包，消除薄透传层与循环依赖，遵循“**在 HTTP 与持久化入口做一次严格校验，内部模块信任类型契约**”的原则：

| 子包 | 核心模块 | 职责边界 |
| --- | --- | --- |
| `biliktv/core` | `config.py`, `credentials.py`, `store.py`, `studio.py`, `models.py`, `events.py`, `preferences.py`, `system.py` | 统一路径与子进程隔离（`PYTHONNOUSERSITE=1`、`-s -B -X utf8`）、跨平台系统凭据加密存储（Windows DPAPI / macOS Keychain / Linux SecretService）、SQLite `RecordStore`、`Studio` 任务编排与离线示例生成、内存 `EventBus`（驱动 SSE）、AI 模型校验下载与存储清理。 |
| `biliktv/api` | `app.py`, `context.py`, `schemas.py`, `routes_*.py` | FastAPI 应用工厂、`SourceProviderError` 故障隔离异常映射、Bearer Token / 同源安全中间件、Pydantic 请求模型与按领域拆分的路由。 |
| `biliktv/media` | `sources.py`, `downkyi.py`, `youtube.py`, `separate.py`, `pipeline.py`, `production.py`, `recordings.py`, `singers.py`, `singer_identity.py`, `timbre.py` | `MediaSourceProvider` 抽象注册表、哔哩哔哩与 YouTube 独立适配器、UVR / BS-Roformer 人声分离、Rubber Band / FFmpeg 升降调混音与字幕压制导出、角色声纹聚类与练习录音音高分析。 |
| `biliktv/lyrics` | `subtitles.py`, `alignment.py`, `lyrics_api.py` | 收敛为三大深模块：歌词工程 schema 校验与 ASS/SRT/LRC 排版渲染（`subtitles.py`）、Whisper 转写与 `stable-ts` 逐字强制对齐（`alignment.py`）、加密配置与多源在线歌词检索（`lyrics_api.py`）。 |
| `biliktv/harmony` | `service.py`, `analyzer.py`, `harmony_structure.py`, `external.py`, `*_worker.py` | `HarmonyService` 统一封装和弦分析任务、结构预览与分析包导出（`service.py`）、内置十二音级频谱和弦估计（`analyzer.py`）、节拍小节结构与人工校对合并（`harmony_structure.py`，保持零相对导入以兼容外部独立模型虚拟环境 worker）。 |
| `biliktv/room` | `party.py`, `output.py`, `casting.py` | 多人共享点歌队列与手机来宾会话、第二屏与 OBS 透明字幕只读会话、UPnP / DLNA 与包厢扫码投屏。 |

## 4. 前端零教程交互架构 (`web/src/`)

前端主导航精简为 **3 个一级入口**（`我的曲库` · `KTV 欢唱房` · `设置与模型`），从曲库点击任意歌曲即进入歌曲编辑工作台，顶部栏提供「继续编辑」一键回跳：

1. **我的曲库 (`features/library/`)**：`LibraryView`、`QuickCreateCard` 与 `creation.ts` 根据 `capabilities.sources` 动态适配在线下载源可用性；所有在线 Provider 均不可用时自动切换为本地音视频导入与离线示例模式。
2. **歌曲编辑工作台 (`features/studio/`)**：去掉伪步骤序号与跨页重复控件，收敛为 **3 个单职责模块页签 + 右上角全局「导出」弹窗**，统一具备 **900ms 防抖自动保存** 与内存级 `Ctrl+Z` / `Ctrl+Y` 撤销栈：
   - **伴奏与混音 (`MixWorkbench` + `RecordingReview`)**：实时多轨静音/独奏/增益、意图勾选式 AI 分轨提取（自动推断 `vocal` / `karaoke` / `gender` 模型组合）、升降调与变速滑块、A-B 慢速循环练习书签、排练段落标记以及可展开的麦克风跟唱音准对比。
   - **歌词与打轴 (`LyricsWorkbench` + `LyricsDialogs` + `WordTimingEditor` + `timelineView`)**：清爽无循环干扰的预览播放器、可视化假名/拼音注音、按键打轴、AI 逐字对齐、角色分配与纯粹的字幕外观样式设置。
   - **和弦谱面 (`HarmonyPanel` + `harmonySheet`)**：直达一级页签（无二级开关嵌套），提供和弦级数解析、节拍小节校准、谱面移调与吉他/钢琴组成音学习。
   - **右上角导出弹窗 (`ExportDialog`)**：与「去欢唱」并列，一站式收拢 MP4（可选烧录字幕）、24-bit WAV、DAW 分轨 ZIP、完整工程备份 ZIP、`.ASS / .LRC / .SRT` 外挂字幕下载，以及采样率、Rubber Band 变调算法与节拍器混音等高级导出参数。
3. **KTV 欢唱房 (`features/room/`)**：`PartyRoom`、`CastPanel` 与 `OutputControls` 提供沉浸式点歌舞台、独立升降调与伴唱预设、手机扫码点歌台、双屏/OBS 与包厢 DLNA 投屏。
4. **设置与模型 (`features/settings/`)**：`SettingsView` 与 `RuntimePanel` 按「本地 AI 模型」「账号与在线搜词（按 `capabilities.sources` 动态渲染 Provider 扫码登录）」「默认创作与画面」「存储、网络与诊断」四页签组织。

## 5. 依赖管理与自动化发布流水线

### 5.1 单一事实源与平台锁文件
- `pyproject.toml` 为唯一版本与直接依赖声明源（同步校验 `biliktv/_version.py` 与 `web/package.json`）。安装项目后，命令行入口 `tiny-ktv` 与 `python -m biliktv.server` 调用同一个 `main()`。
- 仓库维护 4 份纯净生产锁文件：`requirements-core.lock`、`requirements-win.lock`、`requirements-linux.lock`、`requirements-macos.lock`。

### 5.2 统一打包入口 (`scripts/build_studio.py`)
```bash
# 轻量源码工作包（含已构建前端与自包含 .NET Bridge，Python 环境由目标机 uv 安装）
python scripts/build_studio.py --rid win-x64 --profile source --output-dir dist/source

# 保留 YouTube 和本地导入的无 Downkyi 桥接组件包（bundle.json 标记 downkyi_included: false）
python scripts/build_studio.py --rid win-x64 --profile source --without-downkyi --output-dir dist/no-downkyi

# 核心免安装便携包（内置独立 Python 3.12 + FFmpeg + 核心依赖）
python scripts/build_studio.py --rid win-x64 --profile core --output-dir dist/core

# 完整 AI 免安装运行包（内置 Python 3.12 + PyTorch/Whisper/UVR 运行库 + PE 原生 DLL 审计 + 自动 <2 GiB 分卷）
python scripts/build_studio.py --rid win-x64 --profile runtime --clean-unsplit --output-dir dist/release
```

### 5.3 CI 与 Tag 发布工作流 (`.github/workflows/`)
- **`ci.yml`（Push / PR）**：校验三处版本号一致 -> 运行前端 Vitest 与生产构建 -> 运行 .NET 安全测试 -> 在 Windows / Linux / macOS 矩阵运行全量 `pytest tests` -> 构建三平台轻量 `--profile source` 包验证打包链路。
- **`release.yml`（推送 `v*` Tag 或手动触发）**：全量测试门禁且校验 Tag 与版本号严格匹配 -> 原生构建 `win-x64` (`runtime`)、`osx-arm64` (`runtime`)、`linux-x64` (`source`) -> 在含空格与中文路径下执行解压及 `/api/health` 真机启动冒烟测试 -> 汇总 `SHA256SUMS.txt` 并自动发布到 GitHub Releases。


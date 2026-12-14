# tiny-ktv Studio

tiny-ktv 是一款本地优先的卡拉 OK 制作与欢唱工具。上传本地音视频，或粘贴 YouTube、哔哩哔哩的视频链接，即可分离伴奏、用 AI 听写打轴、校对假名或拼音注音与和弦级数，在浏览器或大屏上开唱。

架构设计与发布流水线详见 [工程架构指南](docs/ARCHITECTURE.md)，详细功能说明见 [工作室手册](STUDIO.md)。

## 核心特性

- **曲库与一键导入**：支持本地上传 MP4 / MKV / WAV / FLAC / MP3，也可导入 YouTube 单视频链接（含短链、Shorts、YouTube Music）和哔哩哔哩链接或 BV 号（自动识别分 P）；可用本地 Whisper 自动听写逐字打轴、LRC/TXT 导入与可选联网搜词。
- **四步歌曲工作台（自动保存）**：
  1. **音轨与混音**：UVR MDX 伴奏分离、BS-Roformer 男女声拆分、实时静音/独奏/增益、±12 半音升降调、0.5–1.5× 变速与 20 秒变调试听。
  2. **歌词与时间轴**：可视化点击词块标注假名/拼音、空格键「听歌按键打轴」、AI 逐字强制对齐、色块逐字微调与多角色时间轴鸟瞰图。
  3. **练唱与和弦**：A-B 慢速循环跟唱、麦克风清唱录音与音高曲线对比、十二音级图与和弦级数校对（支持导出 SVG 功能谱与 MIDI）。
  4. **导出与成片**：导出烧录动态歌词的 H.264 MP4、24-bit 无损 WAV、零点对齐的 DAW 分轨 ZIP 或跨机可迁移工程包。
- **KTV 欢唱房与手机扫码点歌**：多人共享点歌队列（每位演唱者可独立设升降调与伴唱声部）、同 Wi-Fi 手机浏览器免装 App 扫码点歌、第二屏/OBS 透明字幕源及 DLNA / 包厢扫码投屏。

## 快速开始

### 方式一：免安装完整运行包（Windows 10/11 x64 · macOS 14+ Apple Silicon）

从 GitHub Releases 下载对应平台的 `tiny-ktv-Studio-<版本>-<平台>-runtime-worker.zip`。Windows 若为 `.zip.001` 分卷，将所有分卷、`Extract-tiny-ktv.cmd` 和 `Extract-tiny-ktv.ps1` 放入同一空文件夹，双击 `Extract-tiny-ktv.cmd` 自动校验解压。

- **本机单人使用**：双击 `start.cmd`（macOS 运行 `sh start.sh`），默认仅监听 `127.0.0.1:8930`，离线可用。
- **开启手机扫码点歌 / 局域网多设备**：运行 `start.cmd --lan`（macOS 运行 `sh start.sh --lan`），服务会自动探测本机局域网 IP 并生成点歌二维码。

AI 模型权重（伴奏分离、男女声拆分、Whisper 识别）在「设置与 AI 模型 → 本地 AI 模型」中按需一键下载。

### 方式二：从源码安装与运行

准备 Git、`uv`、Python 3.12、.NET 10 SDK 与 Node.js 22.12+：

```powershell
# Windows 完整安装
powershell -ExecutionPolicy Bypass -File .\setup.ps1
.\start.cmd
```

```sh
# macOS / Linux 完整安装
sh setup.sh
sh start.sh
```

仅需核心媒体、混音、手动打轴与和弦解析（不安装 PyTorch / Whisper 等本地 AI 库）时，可使用 `requirements-core.lock`：

```powershell
uv venv --python 3.12 .venv
uv pip sync --python .venv\Scripts\python.exe requirements-core.lock
git submodule update --init vendor/downkyicore
dotnet publish bridge/BiliKtv.Bridge.csproj -c Release -o .build
npm --prefix web ci
npm --prefix web run build
.\start.cmd
```

## 开发验证与构建

```powershell
# Python 全量测试
.\.venv\Scripts\python.exe -m pytest tests -q

# .NET 桥接安全测试
dotnet run --project bridge-tests/BiliKtv.SecurityTests.csproj -c Release

# 前端单元测试与生产构建
npm --prefix web test
npm --prefix web run build

# 构建发布包 (--profile 可选 source / core / runtime)
.\.venv\Scripts\python.exe scripts/build_studio.py --rid win-x64 --profile source --output-dir dist/source
```

运行数据默认位于 `.local/studio`（可通过 `--data-dir` 或 `BILIKTV_DATA_DIR` 指定），AI 模型缓存独立存放，升级或重装不会覆盖已有歌曲工程。许可证说明见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)。

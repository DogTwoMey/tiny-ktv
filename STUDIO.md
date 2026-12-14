# tiny-ktv Studio 运行手册

本手册说明 tiny-ktv Studio 的启动模式、工作台操作、局域网点歌、投屏输出、数据备份与发布包构建。内部模块架构见 [工程架构指南](docs/ARCHITECTURE.md)。

## 1. 启动与网络模式

| 场景 | Windows 命令 | macOS / Linux 命令 | 说明 |
| --- | --- | --- | --- |
| 本机单机模式（默认） | `.\start.cmd` | `sh start.sh` | 仅监听 `127.0.0.1:8930`，断网离线可用，不触发防火墙弹窗 |
| 局域网与手机扫码点歌 | `.\start.cmd --lan` | `sh start.sh --lan` | 监听局域网并自动探测本机私有 IPv4，启用欢唱房扫码点歌 |
| 自定义反向代理 / 端口 | `.\start.cmd --lan --port 8930 --public-url https://ktv.example` | `sh start.sh --lan --port 8930 --public-url https://ktv.example` | 适用于局域网 HTTPS 域名代理；DLNA 电视地址可另传 `--cast-url` |

- 重复运行 `start.cmd` 不会中断正在执行的后台分离或导出任务，而是自动在浏览器打开当前运行中的工作室实例。
- 如需安全关闭后台服务，可在「设置与 AI 模型 → 存储、网络与诊断」中点击「停止 tiny-ktv 服务」。

## 2. 界面导航与创作工作流

界面分为四个直观区域：

1. **曲库与添加歌曲**：
   - 在「添加新歌曲」上传本地音视频，或粘贴 YouTube 视频链接、哔哩哔哩链接或 BV 号（自动解析分 P）。
   - **YouTube**：支持普通视频、短链、Shorts、YouTube Music、嵌入链接和已生成回放的直播。先核对标题，点击「开始制作工程」后才下载音视频。链接含播放列表或时间戳时，导入当前视频全片。
   - 请仅导入有权下载和使用的内容。工作室主机需要能访问视频和媒体流；需要账号验证、正在直播或尚未开播的视频无法导入。下载中可在任务列表取消。
   - 选择「伴奏处理方式」（提取伴奏+人声 / 仅保留原声）与「歌词准备方式」（AI 自动听写打轴 / 导入 LRC·TXT / 联网搜词 / 暂不加歌词）。
   - 若首次体验或处于离线环境，可点击「一键生成 16 秒离线示例曲」体验完整流程。
2. **歌曲制作工作台**（所有修改均自动防抖保存，支持 `Ctrl+Z` / `Ctrl+Y`）：
   - **1. 音轨与混音**：实时调节伴奏、男声、女声等各轨静音（M）、独奏（S）与音量；调整 ±12 半音升降调与 0.5–1.5× 速度，支持生成当前位置 20 秒变调试听；提供结构化排练段落标记与外部分轨导入。
   - **2. 歌词与时间轴**：
     - **听歌按键打轴**：点击工具栏「听歌按键打轴」，跟随音乐按 `Space` 标记每句开唱、按 `G` 留出间奏、按 `Backspace` 回退重打。
     - **可视化注音**：点击句下方的任意词块即可直接填写假名、罗马音或拼音（也兼容直接输入 `{文字|读音}`）。
     - **逐字精调与样式**：通过色块时间轴微调逐字扫色节奏，在「字幕外观与下载」中切换 KTV 双行交替/居中排版、字体颜色，并单独下载 `.ASS` / `.LRC` / `.SRT`。
   - **3. 练唱与和弦**：切换「A-B 慢速跟唱与录音音准」或「和弦级数与扒谱校对」，支持麦克风清唱回听、音高轨迹对比、隐藏答案听辨及导出 SVG 功能谱 / MIDI / ChordPro。
   - **4. 导出与成片**：一键导出 H.264 MP4（可选烧录字幕）、24-bit WAV、DAW 分轨 ZIP 或完整可迁移工程包 ZIP。
3. **KTV 欢唱房**：
   - 支持直接演唱制作工程（实时多轨消原唱）或已导出的成片。
   - **手机扫码点歌台**：在 `--lan` 模式下点击「生成点歌二维码」，同网络手机扫码即可浏览曲库并提交点歌与升降调请求，无需安装任何客户端。
   - **多屏与投屏**：「投影、第二屏与直播输出」可生成独立舞台窗口或 OBS 1920×1080 透明歌词浏览器源；「连接包厢大屏」支持标准 DLNA 搜索及纯 K / 海豚星空包厢投屏码识别（详见 [投屏兼容性说明](docs/CASTING_COMPATIBILITY.md)）。
4. **设置与 AI 模型**：
   - **本地 AI 模型**：按需下载、续传、校验 UVR 伴奏模型、BS-Roformer 男女声模型与 Whisper 语音模型（离线导入详见 [模型分发说明](docs/MODEL_DISTRIBUTION.md)）。
   - **账号与在线搜词**：扫码登录哔哩哔哩账号以获取高画质视频流；按需配置 Qwen / OpenAI / Gemini / DeepSeek 联网搜词密钥（凭据通过系统 DPAPI / Keychain / Secret Service 加密存储）。
   - **存储、网络与诊断**：查看磁盘占用、将未引用的历史临时媒体移入可恢复目录，或导出脱敏运行诊断 JSON。

## 3. 依赖锁与构建配置

| 锁文件 / 构建配置 | 包含内容 |
| --- | --- |
| `requirements-core.lock` | FastAPI、Uvicorn、PyAV、FFmpeg、yt-dlp、yt-dlp-ejs、Deno、NumPy、SoundFile、二维码与假名基础库（不含 AI 推理框架） |
| `requirements-win.lock` | Windows x64 完整核心 + CUDA PyTorch / ONNX Runtime / Whisper / audio-separator |
| `requirements-macos.lock` | macOS 14+ ARM64 完整核心 + CPU AI 推理依赖 |
| `requirements-linux.lock` | Linux x64 完整核心 + CUDA AI 推理依赖 |

构建发布包统一使用 `scripts/build_studio.py`：

```powershell
# 源码工作包（全平台通用，体积约 15 MB）
python scripts/build_studio.py --rid win-x64 --profile source --output-dir dist/source

# 核心便携包（内置 Python 3.12 与核心媒体库）
python scripts/build_studio.py --rid win-x64 --profile core --output-dir dist/core

# 完整 AI 免安装运行包（内置全部 AI 运行库并通过 PE 原生依赖审计）
python scripts/build_studio.py --rid win-x64 --profile runtime --clean-unsplit --output-dir dist/release
```

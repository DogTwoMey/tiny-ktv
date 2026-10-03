# BiliKTV Studio

把视频链接和本地音视频做成可反复编辑的 K 歌工程：整理歌词、拆分伴唱、调整调性与速度，输出练唱视频、无损音频、DAW 分轨包或舞台画面。

0.7 的逐项痛点、改进和验收范围见 [全面审查](docs/KARAOKE_REVIEW.md) 与 [验证记录](docs/KARAOKE_VALIDATION.md)。操作细节见 [工作室运行手册](STUDIO.md)。

变拍结构校正、共享演唱队列、来宾点歌、录音回听、ChordPro 与存储恢复的契约和验收边界见[迭代维护](docs/ITERATION_MAINTENANCE.md)；下载、备份、并排升级与回退见[升级与恢复](docs/UPGRADE_AND_RECOVERY.md)。创作页可主动创建包含原创合成媒体的离线练习示例。

React + Material UI 客户端运行于电脑、平板和手机的现代浏览器；Python 服务在电脑上处理媒体。工作室包含创作队列、资源库、歌词时间轴、混音导出、欢唱列表、和声练习和本地偏好。本机默认仅监听 `127.0.0.1`。

## 启动与安装

Windows 10/11 x64 与 macOS 14+ Apple Silicon 可使用各自的 **runtime-worker 完整运行包**：完整解压后，Windows 运行 `start.cmd`，macOS 在包目录运行 `sh start.sh`。包内附带 Python 3.12、核心与 AI Python 依赖、FFmpeg、界面和 .NET 桥接组件；模型权重通过模型管理界面另行准备。详见 [工作室手册](STUDIO.md)。

源码全新安装需要 Git、uv、.NET 10 SDK 和 Node.js 22.12+。Windows 运行 `setup.ps1`，随后双击 `start.cmd`；macOS / Linux 运行 `sh setup.sh`、`sh start.sh`。这些 setup 入口安装完整 AI 环境。

使用构建好的 **source-worker 源码运行包** 时，先安装 uv 和 Python 3.12，再选择包内入口：

| 用途 | Windows | macOS / Linux |
| --- | --- | --- |
| 核心：保留原声、手动歌词、混音、歌曲和声解析、导出和舞台播放 | `install-core.cmd` | `sh install-core.sh` |
| AI：增加人声分离、歌词识别与音频对齐 | `install-ai.cmd` | `sh install-ai.sh` |
| 启动工作室 | `start.cmd` | `sh start.sh` |

包内 `install` 也安装完整 AI 环境。安装入口会同步该包的虚拟环境；从 AI 切回核心会移除 AI 依赖。模型按实际用途下载，设置页显示 AI 组件状态及模型磁盘占用。源码检出的核心安装命令见 [运行手册](STUDIO.md#核心与-ai-依赖)。

已有完整源码环境可补齐工作室依赖并重建界面：

```powershell
uv pip install --python .venv/Scripts/python.exe -r requirements-web.lock
dotnet publish bridge/BiliKtv.Bridge.csproj -c Release -o .build
npm --prefix web ci
npm --prefix web run build
.\start.cmd
```

Windows / Linux 在 CUDA 可用时优先使用 GPU，仅 CUDA 不可用时使用 CPU；GPU 运行失败会报告错误。macOS 当前使用 CPU。macOS 14+ Apple Silicon 与 Linux x86_64 已有依赖锁和启动入口，原生安装、凭据服务、推理及输出设备仍需对应平台实机验收。

## 从素材到资源

1. 在“创作”粘贴 B 站链接、分享文字或 BV/av 号并选择分 P，或上传本地视频、WAV、FLAC、MP3 等音频。纯音频会生成供字幕和视频输出使用的画布。
2. 设置 −12 至 +12 半音及歌词来源。新工程按偏好设置自动准备伴奏与人声音轨；默认在线搜索歌词，也可选本地识别、导入歌词或暂不添加歌词。仅使用核心依赖时，可在偏好设置选择只保留原声；无歌词任务也保留可返回编辑的工程。
3. 在“歌词与时间轴”导入 TXT/LRC，按歌名、歌手和版本检索母本，编辑文本、角色、字体、注音及逐词时间。可对齐全曲、当前行附近、当前角色或待打点/待试听行。
4. 在“混音与导出”选择“我唱男声 / 我唱女声”等配方，独立调节声部增益、升降调和 0.5–1.5 倍速；试听当前播放位置起的原曲 20 秒，再保存配方。
5. 输出带当前歌词的 H.264/AAC MP4、24-bit WAV、DAW 分轨包或完整工程 ZIP。工程 ZIP 可在另一台处理主机导入继续制作；ASS/SRT/LRC 在歌词工作台导出。
6. 在“和声练习”选择导入歌曲或工程，解析实际音源的和弦与参考调性。沿时间轴和音级图定位，循环听原曲片段、对比合成和弦并校正；工程歌词可与和弦双行显示，填写节拍后可导出小节、和弦、歌词功能谱 SVG，或导出保留歌曲实际秒数的 MIDI。
7. 加入欢唱列表，使用连续播放、原声试听、A–B 循环、变速和全屏。可打开独立舞台画面、OBS 透明歌词源，或把成片发到 DLNA 设备。

## 歌词、伴唱与排练

歌词支持主唱、男声、女声和合唱。男声与女声可同时显示，并使用角色颜色和标签；可选 KTV 左右交替布局，保存和声分析后可在歌词旁显示和弦。真实逐词时间驱动高亮，词间停顿停止扫色。没有逐词时间时显示静态歌词，也可选择整行匀速扫色。正文或边界变化会使不再匹配的词时间失效；整句与全部词时间一起平移会保留词间间隔。

任意语言可用 `{文字|读音}` 编辑注音，日语支持自动假名。工程可选主机上已安装的字体，浏览器按需读取同一家族用于显示。跨机导入时应检查字体与缺字。自动歌词识别和对齐使用本地 Whisper / stable-ts；母本检索可配置 Qwen、OpenAI、Gemini 和 DeepSeek，搜索会向所选服务发送歌名、歌手及版本信息，可能产生 API 费用。

生成工程保留完整原声及已生成的伴奏、人声、男声、女声无损分轨。标准与增强分离均记录模型、参数、实际设备和耗时。男女声属于实验性声学分离，合唱、假声、混响与相近音色可能串音，需要试听。Rubber Band 和标准处理可明确选择；缺少 Rubber Band 滤镜时会提示选择其他算法。

乐队可导入从歌曲零秒开始、保持原调原速的鼓、贝司、吉他、键盘、和声和其他轨道。DAW ZIP 内的 WAV 同起点、长度及采样率，另含混音、可选独立 click、段落 CSV 和配方。具体 DAW 宿主和耳返路由仍需人工验收。

歌曲和声解析优先使用工程伴奏，也可选择原曲；分析与听辨使用原调原速的同一音源。和弦时间轴、十二音级图、原曲片段循环、隐藏答案听辨及合成对比帮助逐段听审；可修正和弦、参考调性与时间边界，导出 MIDI / JSON。自动结果是可校正的估计，匹配度不代表正确率；静音、单音或不明确片段可标为 `N`。核心环境即可运行，不下载新模型权重。详见 [歌曲和声与听辨](docs/SONG_HARMONY.md)。

## 第二屏、直播与手机

“欢唱”播放器内展开“投影、第二屏与直播输出”，创建舞台画面或透明歌词地址。舞台页可放到第二屏或投影窗口；将透明歌词地址加入 OBS 浏览器来源即可叠加歌词，建议画布为 1920 × 1080。接收页默认静音，可在舞台接收页开启声音。链接只有舞台读取权限，会随控制端切歌、暂停、定位和变速；关闭工作室页面或点击“停止输出”会撤销链接。

手机或其他机器连接前，在主机开启局域网模式并使用本机私有 IPv4 地址：

```powershell
.\.venv\Scripts\python.exe -m biliktv.server --lan --public-url http://192.168.1.10:8930
```

在设置中复制设备连接链接到手机。这个连接链接具有工作室操作权限，供自己的控制设备使用；展示屏和 OBS 使用单独生成的只读输出链接。防火墙需允许服务端口；DLNA 发现另需 UDP 1900 组播。

排练来宾使用欢唱页“手机点歌”创建的专用链接，仅能查看曲目及自己的点歌请求；主持人审核后进入主机共享队列，可撤销会话。每次演唱独立保存名字、半音、速度与伴唱配方。

DLNA 播放已导出的 MP4，歌词烧录在视频中。实际电视、投影仪、OBS、音频设备的兼容性与同步效果需现场验收。PWA 安装需要浏览器支持及可信 HTTPS；局域网 HTTP 可直接使用页面。HTTPS 反向代理、电视媒体来源和访问凭证说明见 [运行手册](STUDIO.md)。

## 开发与数据

```text
浏览器工作室 / 手机控制 / 只读舞台接收页
                    │ HTTP
本地 Studio：偏好、SQLite 队列、资源库、工程版本保护
  ├─ sources：Bilibili / 本地音视频
  ├─ pipeline / separate / alignment：素材与本地 AI
  ├─ production：分轨、混音、变调变速、DAW 交换
  ├─ subtitles：角色、字体、注音与时间轴
  ├─ harmony：歌曲和弦、参考调性与音级时间轴
  └─ output / casting：舞台、OBS 与 DLNA
```

```powershell
.\.venv\Scripts\python.exe -m pytest tests -q
dotnet run --project bridge-tests/BiliKtv.SecurityTests.csproj -c Release
npm --prefix web test
npm --prefix web run build
git diff --check
```

源码运行数据默认位于 `.local/studio`，模型另存缓存；用户素材、模型和凭据不进入 Git。已有工程导入后引用原位置，备份时同时保留工程目录和媒体。任务可取消，失败或取消后可按已保存请求重试；关闭浏览器后生成任务继续执行，停止服务可使用设置页或前台 Ctrl+C。

构建 source-worker 使用 `scripts/build_studio.py`，完整 Windows 便携包仍使用 `build-release.ps1`。发布前需要完整构建与独立环境验收，源码测试不替代安装包验证。原桌面界面仍可通过 `python -m biliktv.app` 打开；详细格式见 [SUBTITLES.md](SUBTITLES.md)，分离基准见 [BENCHMARK.md](BENCHMARK.md)，许可证见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)。

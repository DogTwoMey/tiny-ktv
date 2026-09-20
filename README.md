# BiliKTV Studio

把视频链接变成可以练唱、编辑歌词和投屏的 KTV 资源。统一的响应式工作室包含制作队列、资源库、歌词时间轴、欢唱列表和本地偏好。

React + Material UI 客户端运行于 Windows、macOS、Linux、Android 和 iOS 的现代浏览器；Python 媒体处理服务运行于电脑。手机连接同一服务，作为制作入口和投屏遥控器。桌面本机默认仅监听 `127.0.0.1`。

## 快速启动

本机已安装过旧版本时，在工程目录执行一次：

```powershell
uv pip install --python .venv/Scripts/python.exe -r requirements-web.lock
dotnet publish bridge/BiliKtv.Bridge.csproj -c Release -o .build
npm --prefix web ci
npm --prefix web run build
.\start.cmd
```

全新 Windows 环境运行 `setup.ps1`，随后双击 `start.cmd`。需要 Git、uv、.NET 10 SDK 和 Node.js 22.12+。脚本使用工程内环境，保留原有 CUDA 依赖锁。

Apple Silicon/macOS 14+、Linux x86_64 在安装上述开发工具后执行：

```sh
sh setup.sh
sh start.sh
```

这两类平台已有独立依赖锁和启动入口，目标平台依赖解析已完成；真实平台安装、系统密钥环与音频推理仍需在对应设备验收。macOS 使用 CPU；有可用 CUDA 的 Windows/Linux 优先使用 GPU。GPU 推理错误会报错。

## 从链接到欢唱

1. 在“创作”粘贴 B 站链接、分享文字或 BV/av 号，解析并选择分 P；也可上传本地视频。
2. 选择移除全部人声、保留原声、移除男声/女声，以及 -6 至 +6 半音。选择自动识别、自行导入歌词或仅生成伴奏。
3. 后台队列执行下载、分离与生成，过程中可以浏览资源、编辑其他工程或取消任务。
4. 在资源库打开歌词工程，同屏播放、修改文本/注音、调整时间、导入 TXT/LRC 或检索歌词母本，再运行本地音频对齐。
5. 逐行审核后导出带歌词的 MP4，也可导出 ASS/SRT/LRC。资源可以加入欢唱列表、连续播放、调节音量和速度、进入全屏。
6. 在设置中保存歌词颜色、字号、预览偏移、下一句提示、默认歌词收集方式和处理选项。

已有工程通过资源库的导入操作注册；主机路径导入只能在处理主机上执行。原有版本 1 字幕工程保持兼容，保存带版本冲突检查和恢复备份。

## 歌词与声音

`karaoke` 模式使用模型实际提供的词/片段起止时间，前奏和词间停顿不会继续扫色。未取得可靠词时间的行显示静态歌词；`sweep` 模式提供按整行时间均匀推进的效果。模型把多个字作为一组时，仍按该组时间高亮。日语注音可编辑，ASS 中的注音保持静态。修改正文或句边界会撤销旧词时间与审核状态。

自动歌词来自本地 Whisper/stable-ts；歌词母本检索支持用户配置的 Qwen、OpenAI、Gemini 和 DeepSeek 服务，检索会发送歌名和歌手，可能产生 API 费用。音视频处理在工作进程所在机器执行。字幕与歌词质量需要人工试听审核。

男女声分离使用专用 BS Roformer，属于实验性声学分离。合唱、假声及相近音色可能串音。新增工作室产物使用 H.264/AAC，面向浏览器与电视播放；HDR 输入需先转换为 SDR。

## 手机连接与 DLNA

在主机明确开启局域网模式，把地址替换成本机的局域网 IPv4：

```powershell
.\.venv\Scripts\python.exe -m biliktv.server --lan --public-url http://192.168.1.10:8930
```

在设置中复制带配对令牌的连接链接到同一局域网的手机。连接链接具有该工作室的操作权限。防火墙需允许所选端口，设备发现使用 UDP 1900 组播。

在“欢唱”选择已导出的 MP4 和发现的 DLNA MediaRenderer，可以开始、暂停和停止投屏。歌词随视频烧录；电视取得绑定设备、限定资源且有时效的媒体地址。真实电视的发现、编码兼容性及连续播放效果需要设备验收。

手机通过普通局域网 HTTP 可使用界面，安装 PWA 及离线外壳需要可信 HTTPS。支持配置 HTTPS 反向代理来源并为电视单独提供 HTTP 媒体来源，具体见 [工作室运行手册](STUDIO.md)。

## 架构与扩展

```text
电脑 / 手机浏览器与 PWA
            │ 统一认证 HTTP 接口
            ▼
本地 Studio：偏好、SQLite 队列与资源库、工程版本保护
  ├─ 来源：Bilibili / 本地媒体 → source_provider.acquire
  ├─ 媒体：下载 → GPU/CPU 分离 → 识别/对齐 → FFmpeg 导出
  ├─ 凭据：Windows DPAPI / macOS Keychain / Linux Secret Service
  └─ 投屏：SSDP 发现 → AVTransport 控制 → 限定资源 HTTP 媒体
```

增加视频平台时实现来源适配器，不改歌词界面；耗时分析通过可取消的工作队列组织。后续抖音解析、在线多模态分析及独立电视接收端的接入位置、数据边界和验收要求见 [STUDIO.md](STUDIO.md)。

## 开发与验证

本次自动化、浏览器、GPU 与平台验证范围见 [STUDIO_VALIDATION.md](STUDIO_VALIDATION.md)。

```powershell
.\.venv\Scripts\python.exe -m pytest tests -q
dotnet run --project bridge-tests/BiliKtv.SecurityTests.csproj -c Release
npm --prefix web test
npm --prefix web run build
git diff --check
```

源码数据保存在 `.local/studio`，包括偏好、任务、上传媒体和资源库；API 密钥沿用独立加密存储。模型缓存和用户数据不进入 Git。关闭浏览器后服务仍可继续执行任务；前台运行时用 Ctrl+C 停止服务。

Windows 便携包构建入口仍为 `build-release.ps1`，构建时包含工作室静态资源及服务依赖，启动器打开浏览器工作室。正式发布前须运行完整构建与独立环境验收；源码验证不能替代安装包验证。

需要继续使用原桌面界面时可运行 `python -m biliktv.app`。详细歌词格式与原生编辑器操作见 [SUBTITLES.md](SUBTITLES.md)，既有需求记录见 [SUBTITLE_REQUIREMENTS.md](SUBTITLE_REQUIREMENTS.md)。分离速度基准见 [BENCHMARK.md](BENCHMARK.md)，来源及许可证见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)。

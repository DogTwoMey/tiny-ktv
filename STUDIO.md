# BiliKTV Studio 使用与架构

Studio 将链接解析、本地视频、人声处理、歌词编辑、练唱和投屏放在同一个浏览器工作室中。React 与 Material UI 提供响应式界面；Python 处理主机负责下载、推理、转码和本地资源库。电脑、平板和手机可以连接同一台处理主机。

## 从素材到欢唱

1. 粘贴哔哩哔哩链接并选择分 P，或上传本地视频；账户登录和在线歌词服务在设置中配置。
2. 选择人声处理、升降调和歌词来源。自动识别使用本地模型；手动导入可以使用纯文本或带行时间的 LRC。
3. 在资源库打开歌词工作台：画面预览、原声试听、时间定位、歌词与注音编辑在同页完成。纯文本歌词可再次运行音频对齐。
4. 逐行检查歌词、注音和起止时间，保存并审核后导出 H.264/AAC MP4。也可导出 ASS、SRT、LRC。
5. 在播放器中练唱，使用音量、播放速度、下一句提示和全屏；将已导出的成片发送到局域网 DLNA 播放设备。

歌词偏移是浏览器试听偏好；导出以工程保存的时间轴为准。工程预览中的动态歌词由页面绘制，电视需要播放经过字幕烧录的成片。

## Windows 启动

首次安装在项目目录执行 `setup.ps1`，完成后双击 `start.cmd`。启动脚本运行 `.venv\Scripts\pythonw.exe -m biliktv.server`，打开本机工作室。

已有项目虚拟环境时，可补齐工作室依赖并构建界面：

```powershell
uv pip install --python .venv\Scripts\python.exe -r requirements-web.lock
dotnet publish bridge/BiliKtv.Bridge.csproj -c Release -o .build
npm --prefix web ci
npm --prefix web run build
.\start.cmd
```

需要查看启动错误时，在终端运行 `.\.venv\Scripts\python.exe -m biliktv.server --no-browser`。默认服务地址为 `http://127.0.0.1:8930`；正常启动打开的链接包含本机访问凭证。同一数据目录重复启动会校验并打开正在运行的工作室。

关闭浏览器后服务继续运行。在设置页的「工作室服务」选择「停止工作室」并确认，可结束后台服务；前台运行也可使用 Ctrl+C。更换本机或局域网启动模式前，先保存工作并停止现有服务。

## macOS 与 Linux 处理主机

准备 uv、Python 3.12、.NET 10 SDK 和 Node.js 22.12 或更新版本，在项目目录运行：

```sh
sh setup.sh
sh start.sh
```

`setup.sh` 按系统选择依赖锁，构建下载组件和前端：

| 目标 | 依赖锁 | 当前验证范围 |
| --- | --- | --- |
| macOS 14+，Apple Silicon ARM64 | `requirements-macos.lock`，CPU 依赖 | 已完成目标平台依赖解析；原生安装、推理、账户钥匙串仍需实机验收 |
| Linux x86_64 | `requirements-linux.lock`，CUDA 依赖 | 已完成目标平台依赖解析；驱动、推理、桌面凭据服务仍需实机验收 |

推理继续遵循 CUDA 优先：仅 CUDA 不可用时使用 CPU；GPU 运行失败会报告错误。macOS 当前使用 CPU 路径。Linux 需要可用的 NVIDIA 驱动才能使用 CUDA，账户持久化需要已解锁的 Secret Service。

重新解析 macOS 锁时设置 `MACOSX_DEPLOYMENT_TARGET=14.0`。依赖解析通过与平台安装包发布、实机运行验收是不同步骤。

## 多平台源码运行包

构建机准备 Node.js、.NET 10 SDK、Python 3.12 与递归子模块后，可运行 `python scripts/build_studio.py --rid win-x64 --output-dir dist/studio`；目标也可选 `linux-x64` 或 `osx-arm64`。省略 `--rid` 时仅在已支持的主机架构上自动选择。脚本使用当前工作区源码，构建前端和独立 .NET 下载组件，输出按平台命名的 ZIP 与 `.zip.sha256` 校验文件，并拒绝覆盖已有文件。

解压后先安装 uv 和 Python 3.12，Windows 运行 `install.cmd`，macOS/Linux 运行 `sh install.sh`，再运行包内启动脚本。包中附带源码、界面、下载组件、依赖锁与许可证；Python 依赖和模型在处理主机安装。运行无需检出子模块或安装 .NET SDK。它属于源码运行包，平台实机验收与完整独立安装包发布另行进行。

GitHub Actions 的 `source-worker-build` 作业配置了三个对应平台的构建与 ZIP 上传；配置本身不表示远程 CI 已经通过。

## 手机连接与 PWA

默认仅监听本机。需要手机或电视访问时，使用处理主机的真实局域网 IPv4 地址：

```sh
python -m biliktv.server --lan --public-url http://192.168.1.10:8930
```

这里的 `python` 指项目虚拟环境的解释器。Windows 可写成 `.venv\Scripts\python.exe`，macOS/Linux 可写成 `.venv/bin/python`。在设置中复制设备连接链接到手机浏览器；保持主机运行，并允许私有网络中的相关端口和 SSDP 发现通信。

PWA 安装依赖浏览器支持和安全上下文。为手机提供受信任的 HTTPS 反向代理后，可将浏览器入口与电视媒体入口分开：

```sh
python -m biliktv.server --lan --public-url https://ktv.example --cast-url http://192.168.1.10:8930
```

让 `ktv.example` 在本地网络解析到处理主机，代理转发到本机 8930 端口，并保留正确的 Host 和 HTTPS 协议信息；手机须信任证书。电视通过 `--cast-url` 指定的私有 HTTP 地址直接读取媒体。

连接凭证位于初始链接的 `#token` 片段；媒体请求也可能携带查询参数凭证。服务关闭 HTTP 访问日志，反向代理也应避免记录凭证查询参数。只将连接链接交给自己的设备。

手机与 PWA 承担界面、上传、点歌和遥控，生成任务在主机执行。离线缓存仅保存页面外壳；媒体、API 数据和模型任务需要主机在线。Android/iOS 原生推理、商店安装包尚未交付。

## 歌词时间与工程兼容

继续使用 `version: 1` 字幕工程。每行保留 `start`、`end`、`tokens`、`reviewed`，可选的逐词时间如下，单位为媒体绝对秒数：

```json
{
  "words": [
    {"text": "春", "start": 1.2, "end": 1.7},
    {"text": "风", "start": 2.1, "end": 2.6}
  ]
}
```

词组必须非空、按时间排序、互不重叠且位于本句范围内，拼接文字须与歌词正文完全一致。对齐和识别仅保留可用的真实模型时间；模型输出多字词组时按词组跟踪。间奏期间高亮停止推进。

`karaoke` 样式使用这些时间导出 ASS `\kf`；缺少时间的行静态显示。日语注音在 ASS 中保持静态。`static` 显示整行，`sweep` 提供整行匀速扫色。纯文本估算行时间和普通 LRC 行时间不会自动成为逐字时间。

修改正文或句子边界会清除旧逐词时间并取消审核；仅改注音保留正文时间并重新等待审核。保存采用工程修订号：其他窗口先保存后，旧修订返回 HTTP 409。有效保存及重新对齐前保留相邻 `.backup.json`，非法输入不覆盖原工程。

字体按 Windows、macOS 和 Linux 的已安装中日文字体查找；也可设置 `BILIKTV_FONT` 为字体文件路径。自定义字体同时用于预览测量和烧录；分发字体时遵守字体自身许可。

## 偏好、任务与本地数据

设置保存主题、默认人声处理、升降调（−6 至 +6 半音）、歌词来源、语言、识别模型、歌词字号与颜色、播放偏移、下一句提示和连续播放偏好。它们属于该处理主机，各客户端共享。

默认数据目录为项目的 `.local/studio`；`--data-dir` 可指定其他位置。`studio.sqlite3` 保存资源索引、任务和偏好，`uploads` 保存上传素材，`library` 保存生成结果，`access.token` 保存连接凭证。导入已有工程时，资源库引用原工程位置。

单个处理队列串行执行媒体任务，避免同时占满 GPU；界面请求独立响应。排队任务可立即取消，运行中的任务会停止所属下载或处理进程。服务重启将中断的任务标记为失败，可重新提交；已完成资源保留。

备份时停止服务并复制数据目录，以及导入工程所在目录和媒体。每个数据目录只运行一个处理服务进程。

Windows 账户与歌词 API 凭证使用当前用户的 DPAPI；macOS 使用 Keychain，Linux 使用 Secret Service。界面读取在线服务设置时不回传保存的 API 密钥。选择在线歌词搜索才会请求配置的服务；本地转录与对齐在主机执行。

## DLNA 投屏

主机实现 SSDP 发现、AVTransport 控制点和受限 HTTP 媒体服务。电视或盒子需要已经提供 UPnP/DLNA MediaRenderer 服务；从工作室选择设备后可播放、暂停和停止投屏，接口还支持读取设备状态。

投屏链接只对应选定资源，绑定选定播放设备的 IP，最长有效 6 小时；主机持续提供文件与 Range 请求。跨子网、访客 Wi-Fi、AP 隔离或拦截组播的网络可能需要调整网络配置。

电视接收 H.264/AAC MP4，歌词审核导出后烧录进画面。实际解码能力、远程控制行为和音画同步需要逐台设备验收。普通手机上的工作室页面是控制界面；为旧电视或 Android 盒子开发专用接收端，可作为独立配套应用继续实现，目前没有打包的接收端 App。

## 扩展边界

| 模块 | 职责 |
| --- | --- |
| `web/` | 响应式 UI、歌词工作台、播放器与 PWA 外壳 |
| `server.py` | 同源与凭证校验、输入边界、媒体及投屏接口 |
| `studio.py` / `preferences.py` | 持久资源库、任务生命周期、工程修订和设置 |
| `sources.py` | 素材解析与获取，现有哔哩哔哩和本地来源 |
| `pipeline.py` / `alignment.py` / `subtitles.py` | 分离、转码、对齐、歌词格式和导出 |
| `casting.py` / `credentials.py` | 局域网投屏协议和系统凭据存储 |

新来源通过 `source_provider.acquire(work, page)` 返回 `title`、`video`、`audio`，或返回 `title` 与分段 `segments`，复用后续音频和字幕处理。抖音适配可在这一边界实现，其登录与解析能力需另行接入。

在线多模态分析适合作为独立、可取消的后台任务：明确模型输入、进度和结果，再写入待审核工程。当前没有自动上传音视频到多模态服务的流程；新增上传功能应由用户主动选择并明确所用服务。

平台运行、手机 PWA 安装、真实账户重启恢复和电视投屏都需要对应设备验收。自动化检查结果记录在项目测试与交付记录中。

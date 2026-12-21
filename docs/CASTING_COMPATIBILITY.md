# 包厢二维码与 DLNA 投屏

核查日期：2026-10-04。

tiny-ktv 支持纯 K / 海豚星空包厢二维码认证，以及普通 DLNA 设备搜索。运行 tiny-ktv 的笔记本需要接入包厢允许的投屏网络，并以局域网模式启动。接收端还须能通过主机的私有 HTTP 地址读取已导出的 MP4。

## 包厢连接

1. 在包厢屏幕选择“大屏投屏”。
2. 在“欢唱房 → 设备与邀请 → 大屏投屏”中上传当前二维码的截图或照片，也可粘贴扫码得到的链接。
3. 核对包厢名称，点击“连接包厢”。确认接收设备的 IP 与当前包厢一致，点击“信任此大屏”。
4. 在“投屏成片”按工程名或歌手搜索，点击工程卡片。按演唱声部或角色、速度、升降调、歌词烧录状态和导出时间选择 MP4，再点击“投屏所选成片”。核对确认框中的接收设备、IP 和成片版本，点“立即投屏”发送；取消会保留选择，不发起投屏。
   - 暂无成片时，卡片下方直接显示现场导出设置。已有成片时，也可以点击“现场导出”制作新版本。
   - 调整升降调、速度和音轨静音，点击“导出 MP4 并选中”。这些设置只用于本次导出。导出完成后核对版本和接收设备，再点击“投屏所选成片”。
5. 面板会检查接收端是否发起视频读取，也可点击“检查投屏状态”再次查询。确认画面和声音后，使用播放、暂停、停止按钮遥控。

一次只信任一台大屏。换包厢时扫码连接新设备或从发现列表中选择，再点击“切换可信大屏”。切换或取消信任会撤销旧的媒体链接，已缓冲的视频可能继续播放。信任设置只在本次服务运行期间生效，不修改系统防火墙。

自定义客户端在投屏或遥控前，须通过 `PUT /api/cast/trust` 提交已配对或发现设备的 `device_id` 和 `address`，分别使用设备返回的 `id` 和 `address`。同一路径的 GET 查询当前信任，DELETE 取消信任。

二维码认证成功的包厢连接在本次 tiny-ktv 主机运行期间保持可用，检查状态、切换成片和遥控不会因普通 DLNA 搜索缓存的 5 分钟期限而要求重新连接。主机重启或接收端授权失效后，使用包厢当前二维码重新连接。

手机 Web 使用系统文件选择器，可从相册选取 PNG、JPEG 或 WebP 图片，单张最多 10 MB、5000 万像素。图片由主机本地识别，处理旋转照片；识别失败或出现多个包厢码时会提示重新选择或裁剪。上传的图片只在内存中处理。二维码链接只用于当前页面和连接请求，连接成功后清空输入。

手机操作时，设备认证、DLNA 控制和视频发送仍由运行 tiny-ktv 的主机完成；主机需要能访问包厢接收端。

## 普通 DLNA 连接路径

1. 手机或电脑浏览器请求 `/api/cast/devices`，运行 tiny-ktv 的 Python 主机发送 SSDP 搜索。搜索并不发生在手机上。
2. 主机向 `239.255.255.250:1900` 发送 `MediaRenderer:1` 查询，校验设备说明中的 `AVTransport` 服务。当前只接受私有 IPv4 HTTP 端点，搜索使用操作系统选择的组播出口。
3. 用户核对设备名称与地址，选中并信任自己的大屏。主机用 `SetAVTransportURI` 和 `Play` 推送已导出的 MP4，并提供播放、暂停、停止控制。
4. 接收设备直接从主机读取视频。媒体票据绑定资源、接收设备地址和有效期，不能用工作室控制链接替代。

因此，主机需要以局域网模式运行，主机与接收设备需要互相可达，网络需要允许 SSDP 组播和媒体 HTTP 访问。手机连接包厢 Wi-Fi、主机仍在家中时，本面板无法通过手机发现包厢设备。局域网启动与 HTTPS / 媒体地址配置见 [运行手册](../STUDIO.md#手机连接与-pwa)。

## 视频读取状态与黑屏排查

点击“投屏所选成片”后，在弹窗中核对大屏名称、IP 和成片版本。点击“立即投屏”直接发送一次成片，替换当前内容；点击“取消”、按 Esc 或点击弹窗外侧均不发送。发送前不查询播放状态，也不停止当前播放。

包厢常规演唱也可能让接收端报告 `PLAYING`。面板将设备状态与本机成片的读取记录分开显示，状态轮询不控制播放。手动停止时，遥控区向 `POST /api/cast/control` 提交 `action: "stop"` 和 `manual_stop: true`。旧页面的自动停止请求会被拒绝，请在主机重启后刷新页面。

接收端接受 `Play` 指令或报告 `PLAYING`，只能证明控制请求成功。面板还会检查当前媒体票据是否收到成功的 `GET` 请求（HTTP 200 或 206）；`HEAD` 请求和读取错误不会记为开始读取。读取成功后仍须现场确认画面与声音。

若提示“大屏尚未读取视频”，先确认主机入站防火墙允许实际取流设备访问媒体端口，再检查接收端是否接受媒体地址和元数据，以及网络是否允许接收端主动连接主机。跨网段投屏需要双向可达；二维码认证成功并不能证明这条回连链路畅通。没有收到媒体请求，不能单独证明门店网络隔离。

Windows 的程序防火墙规则须匹配 WFP 实际识别的应用路径。此次 uv Python 的进程显示路径为 `cpython-3.12-windows-x86_64-none/python.exe`，但 WFP 连接事件中的应用路径为 `cpython-3.12.13-windows-x86_64-none/python.exe`。绑定前者的规则虽然启用，仍未匹配入站连接。通过短时 UPnP 状态通知回连与 `pktmon` 抓包确认数据包到达笔记本，再读取 `netsh wfp show netevents`，定位到 `Query User Default` 阻止事件及实际应用路径。将已授权规则的程序路径改为后者后，A06 成功读取成片。端口、接收端地址、主机地址、WLAN 和 Public 配置限制均保留。

排查此类问题时，应以 WFP 事件中的应用路径核对规则，不能仅凭进程列表路径或规则“已启用”判断放行成功。Python 更新或运行路径变化后需重新核对。诊断命令依据见 [Microsoft 的 netsh wfp 文档](https://learn.microsoft.com/en-us/windows-server/administration/windows-commands/netsh-wfp)。

## 与 BubbleUPnP 的现场对比

对比对象为 Android BubbleUPnP 4.6.7.1，连接同一个 A06 接收端。用户确认手机上的相同导出 MP4 可正常播放；手机 HTTP 响应的文件大小为 131,355,666 字节，与主机文件一致，读取的前 64 KiB 指纹也一致。

| 项目 | BubbleUPnP 现场结果 | tiny-ktv 当前实现 |
| --- | --- | --- |
| 媒体提供者 | 手机内置本地媒体服务 | Windows 主机上的 Python 服务 |
| 媒体地址 | 手机私有 IPv4、动态端口、`/b64/…mp4` | 主机配置的私有 HTTP 地址、媒体端口、限时票据路径 |
| HTTP 读取 | 笔记本实测 `HEAD` 200、`Range GET` 206，返回 `Content-Length`、`Accept-Ranges`、`video/mp4` | `FileResponse` 提供相同读取能力；修正防火墙程序路径后，A06 读取返回 HTTP 206，现场画面和声音正常 |
| DIDL 媒体描述 | `size`、`resolution`、`duration`，以及 DLNA profile、操作能力与 flags | `videoItem` 和 `http-get:*:video/mp4:*`，未提供上述文件属性 |
| 读取权限 | 笔记本也能读取手机提供的当前资源；手机日志确认 A06 自身发起媒体 GET | 媒体票据限定接收端 IP 和有效期；现场防火墙规则同样限定该 IP |
| 控制与授权 | 成功启动日志显示先确认 `STOPPED`，再发送完整 DIDL；尝试播放模式后等待 100 ms，随后开始取流；日志未包含原始授权报文 | 纯 K 二维码 `SetAuthorization`，固定 `InstanceID=0`，`SetAVTransportURI` 后立即 `Play` |

相同成片在手机端能播放，说明接收端支持该文件的编码，也说明现场存在本地 HTTP 投屏路径。两种方案的媒体提供者不同，不能据此证明接收端能访问笔记本。

交叉测试先使用 tiny-ktv SOAP 控制实现、成功日志中的完整 DIDL 和手机媒体地址，用户确认 A06 画面和声音正常。最终修正 Windows 防火墙规则的程序路径后，tiny-ktv 原生投屏流程直接提供笔记本上的同一 MP4，A06 发起 HTTP 206 读取，用户再次确认画面和声音正常。本次故障的已验证原因是笔记本入站规则未匹配实际 Python 应用路径；现有通用 DIDL 与播放顺序足以完成本次投屏。

BubbleUPnP 成功日志中的 `SetPlayMode` HTTP 500 和 `findRoutableConnector` 警告均未阻止本次播放。其 baseline/SD profile 与文件的实际 High/1080p 编码不一致，不能直接作为本工程的通用媒体格式声明。

修正前曾对播放等待、完整 DIDL、手机形式的媒体路径和免重复认证流程做独立对照，均未解决电脑供片。这些对照未被加入生产实现。最终验证使用现有二维码认证、通用 DIDL 和限时媒体票据，不依赖手机媒体服务。

用户提供的 `com.bubblesoft.android.bubbleupnp_log.txt` 包含 1260 行，记录开始后约 0.75 秒便查询到 `PLAYING`，约 18 秒收到 A06 地址发起的 `Range: bytes=71295248-` 请求。手机从本地内容 URI 提供 131,355,666 字节的目标 MP4。该记录确认实际取流地址与 tiny-ktv 的票据限制一致，但没有包含 `SetAVTransportURI`、授权操作或完整 SOAP 请求体，无法还原首次启动播放的请求顺序。

补充日志 `com.bubblesoft.android.bubbleupnp_log(1).txt` 记录了重新开始播放：第 625 行查询到 `STOPPED`，第 1032 行包含媒体 URI 与完整 DIDL，第 1039 行记录等待 100 ms，第 1054–1067 行记录 A06 从 `bytes=0-` 读取目标文件，第 1072 行查询到 `PLAYING`。笔记本交叉测试使用该条完整 DIDL 原文，不重新序列化其命名空间。该日志帮助验证了控制端与媒体提供端的差异；Windows WFP 事件最终确定了电脑供片的阻断点。

使用真实成片、相同来源地址和请求头，在隔离的 tiny-ktv 应用中重放上述 Range 请求，得到 HTTP 206、`Content-Range: bytes 71295248-131355665/131355666`；响应体共 60,060,418 字节，SHA-256 与原文件相应区间一致。这验证了应用内媒体路由的响应，不代表 A06 到笔记本的实际网络访问已成功。

采集首次播放过程时，在 BubbleUPnP 的 `More > Settings > Control` 开启 `logging to file`，通过 `More > Exit` 退出后重新打开。先停止当前投屏，再从媒体库重新选择目标成片投到 A06；画面和声音正常后退出应用并保存日志。不要仅恢复已在播放的会话。此手机实测日志位置为 `Download/com.bubblesoft.android.bubbleupnp_log.txt`；旧版 Android 位于 `Android/data/com.bubblesoft.android.bubbleupnp/log.txt`。同时保存同目录中的 `prev_com.bubblesoft.android.bubbleupnp_log.txt`（若存在），保存前不要重新启动应用，以免覆盖日志。记录只需覆盖本次投屏；分享前隐藏房间认证令牌和无关资源链接。操作依据见 [BubbleUPnP 开发者的日志采集说明](https://groups.google.com/g/bubbleupnp/c/Oyw0HLg_dkU)。

## 二维码连接协议

| 入口 | 解析方式 |
| --- | --- |
| `wx.chunk.cn/projection/login` | 解码 `projection_url` 的 Base64 内容，得到海豚星空连接链接 |
| `conn.dolphinstar.cn/Remote` | 读取接收端 `url`、认证 `token` 和设备 `name` |

链接在本机解析。接收地址仅接受私有 IPv4 HTTP 来源；外部网页地址、任意控制路径、重定向及含用户凭据的接收地址会被拒绝。

主机向二维码指定接收端的 `ConnectionManager` 服务发送 `SetAuthorization(Token, Enable=1)`，再查询 `AVTransport.GetTransportInfo`。两步成功后注册接收设备并选中，随后复用现有 DLNA 播放、遥控与媒体票据流程。二维码连接直接访问指定设备。

## 公开资料依据

- [OCF UPnP FAQ，Discovery 1.1–1.2](https://openconnectivity.org/foundation/faq/upnp-faq/)：标准 UPnP 通过 SSDP 查询设备或服务，再读取设备描述确定能力。
- [海豚星空官方接收端指南](https://dolphinstar.cn/g/hotel_deploy.html)：设备先认证，再通过 DLNA / AirPlay 投屏。
- [海豚星空官方网页发送端](http://conn.dolphinstar.cn/pages/tele/simple/dest/app.min.js)：本次认证和控制接口的来源。
- [ZXing-C++ Python 接口](https://github.com/zxing-cpp/zxing-cpp/blob/master/wrappers/python/README.md)：本地图片解码。
- [BubbleUPnP 官方功能说明](https://bubblesoftapps.com/bubbleupnp/)：Android 内置本地 DLNA 媒体服务与播放器控制功能。

## 现场验收

在门店允许使用投屏的前提下，记录接收应用名称和版本、包厢屏幕上的连接方式、扫码后的页面类型，以及主机接入的网络。分享记录时隐藏房间码、临时令牌和完整配对链接。

按屏幕指引把主机接入投屏网络，上传当前二维码并连接包厢。使用短 MP4 验证画面、伴奏、烧录歌词及播放 / 暂停 / 停止；设备认证成功与实际播放成功分别验证。

已用提供的纯 K 包厢原始照片验证图片识别和嵌套链接解析。自动化测试覆盖认证 SOAP、控制查询、上传与权限边界、格式限制、媒体读取状态和失败处理；前端进行了测试与生产构建。

2026-10-04 的 A06 现场验证已通过：tiny-ktv 原生投屏流程从笔记本 `192.168.18.62:8930` 提供《星穹铁道最浪漫的支线》的已导出 MP4，接收端 `192.168.254.5` 成功发起 HTTP 206 读取，服务端记录 `media_requested=true`，用户确认画面和声音正常。实际媒体地址为 tiny-ktv 的 `/api/cast/media/…` 票据路径。修正后的抓包记录到持续的视频传输，未再出现此前的入站丢包。本次验证限定于该接收端、文件和现场网络。

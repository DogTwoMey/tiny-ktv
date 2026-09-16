# BiliKTV

将哔哩哔哩链接或分享文字转成适合练唱的本地 KTV 视频。Windows 中文桌面应用。

## 使用

本机工程：`D:\BiliKTV`。双击 `start.cmd`。

1. 点击“扫码登录”，使用哔哩哔哩手机 App 扫码并在手机上确认。程序不索取密码；登录态只存在下载子进程内存中。退出登录、关闭程序或取消任务后需重新登录。
2. 粘贴分享文字、视频网址、`b23.tv` 短链接、BV 号或 av 号，点击“解析视频”。选择需要的分 P。
3. 选择消除全部人声、保留人声、仅消除男声或仅消除女声；选择 -3 至 +3 key，每 key 为一个半音。
4. 选择输出目录，点击“制作 KTV 视频”。也支持直接处理已有本地视频。

程序选择当前账号可以访问的最高分辨率视频，复制视频流并重新编码处理后的音轨为 320 kbps AAC，输出 MP4。分辨率、帧率和原始视频编码保留；不通过放大画面伪造高清。AV1/HEVC/HDR 的播放效果取决于播放器。升降调保持时长，音频按源视频时长补齐或裁切。

原视频烧录的字幕和歌词会保留。本版不生成歌词，不做自动转写或逐字高亮；本地文件的外挂字幕也不会自动带入。

男女声分离采用专用 BS Roformer 模型，流程是“伴奏／人声分离 → 男／女人声分离 → 伴奏与保留人声混音”。这是实验性声学分离，合唱、假声、相近音色可能串音，不能保证完全消除。它不是按基频阈值判断性别。

## 新机器安装

```powershell
git clone --recurse-submodules https://github.com/DogTwoMey/bili-ktv.git D:\BiliKTV
cd D:\BiliKTV
.\setup.ps1
.\start.cmd
```

需有此私有仓库的访问权限、Git、[uv](https://docs.astral.sh/uv/getting-started/installation/) 和可访问 GitHub/NuGet 的网络。安装脚本在工程内创建 `.venv` 和 `.dotnet`，不改动原来的 UVR 或 DownKyi 安装。Python 3.12、.NET 10，Python 依赖完整版本见 `requirements.lock`。

首次分离会下载缺少的模型；若本机存在 UVR 的 `UVR-MDX-NET-Inst_HQ_3.onnx` 则先复制复用。普通模型约 67 MB，男女声模型约 527 MB。权重有 SHA-256 校验，下载中断使用 `.part` 文件，下次可恢复。CPU 可运行；长视频及男女声模型较耗时，界面可取消。

## 架构与凭据边界

```text
Tkinter 桌面界面
  ├─ 私有 stdin/stdout 管道 → .NET 桥接 → DownKyi Bilibili API
  │                                      └─ 内存 Cookie provider
  └─ 本地媒体 → audio-separator / UVR 模型 → FFmpeg → MP4
```

- `bridge/` 引用 submodule 中真实的 DownKyi Core 和 Infrastructure：复用二维码登录会话、回调校验、视频信息、WBI 签名与播放地址解析；没有复制 B 站 API 实现。
- 不调用 DownKyi 的 `LoginHelper.SaveLoginInfoCookies`、磁盘设置存储或账号历史。不会读取用户已有 DownKyi/浏览器的账号凭据。
- 二维码只在内存生成并显示。Cookie、refresh token、扫码密钥和带签名媒体 URL 不写入配置、日志、命令行或 Git。Cookie、refresh token 和媒体 URL 不返回桌面；桌面只接收登录状态及显示二维码所需的临时扫码地址。
- CDN 下载不携带账户 Cookie，逐跳检查媒体域名；短链接只允许 B 站域名。异常回复使用固定错误码，避免异常正文泄露 URL 或凭据。
- 不启动 HTTP 服务器，不使用云端分离服务。项目不上传用户视频或音频。
- 正常完成、失败、取消会清理本次工作目录；断电或强制结束进程可能留下 `.work` 中的媒体临时文件，可关闭程序后手动删除。模型缓存和输出目录不入 Git。

## 依赖维护

主工程为 private；`vendor/downkyicore` 和 `vendor/uvr` 指向本账号的 public fork，并固定 Git 提交。UVR 的 GUI 源码保留为 submodule；无头推理由 `audio-separator` 调用兼容 UVR 模型，避免自动操纵已安装 GUI。

```powershell
git submodule update --init --recursive
git -C vendor/downkyicore fetch upstream
git -C vendor/uvr fetch upstream
# 评估并合并上游变更后，在依赖 fork 推送已验证的提交；
# 再更新主工程的 gitlink，并运行下面的验证命令。
```

新克隆的 submodule 如无 `upstream`：分别添加 `https://github.com/crazysmile-PhD/downkyicore.git` 与 `https://github.com/Anjok07/ultimatevocalremovergui.git`。不要直接更新到浮动分支后跳过验证。

## 开发验证

```powershell
.\.dotnet\dotnet.exe publish bridge/BiliKtv.Bridge.csproj -c Release -o .build
.\.dotnet\dotnet.exe run --project bridge-tests/BiliKtv.SecurityTests.csproj -c Release
.\.venv\Scripts\python.exe -m pytest tests -q
git diff --check
```

测试包含分享解析、短链接边界、Windows 文件名、取消、±3 半音的实际音高、输出时长、原始视频流 SHA-256 一致性，以及桥接协议。需要登录的高清权限和不同作品的分离听感必须人工实测。网络错误或 B 站风控会明确返回失败，不伪装为成功。

来源与许可见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)。

# BiliKTV

将哔哩哔哩链接或分享文字转成适合练唱的本地 KTV 视频。Windows 中文桌面应用。

## 使用

本机工程：`D:\bili-ktv`。双击 `start.cmd`。

1. 点击“扫码登录”，使用哔哩哔哩手机 App 扫码并在手机上确认。程序不索取密码；登录成功后由桥接进程使用 Windows DPAPI 加密 Cookie，保存在 `%LOCALAPPDATA%\BiliKTV\session.dat`，仅当前 Windows 用户可解密。下次启动自动验证并恢复，过期后重新扫码；“退出登录”会清除保存的登录态，关闭程序或取消任务会保留。
2. 粘贴分享文字、视频网址、`b23.tv` 短链接、BV 号或 av 号，点击“解析视频”。选择需要的分 P。
3. 选择消除全部人声、保留人声、仅消除男声或仅消除女声；选择 -6 至 +6 key，每 key 为一个半音。
4. 选择输出目录，点击“制作 KTV 视频”。也支持直接处理已有本地视频。

程序选择当前账号可以访问的最高分辨率视频。未启用自动字幕时，复制视频流并重新编码处理后的音轨为 320 kbps AAC，输出 MP4；分辨率、帧率和原始视频编码保留。AV1/HEVC/HDR 的播放效果取决于播放器。升降调保持时长，音频按源视频时长补齐或裁切。

原视频烧录的字幕和歌词会保留。可勾选“自动生成字幕（先审核）”，选择语言和本地 Whisper 模型，生成按句显示的字幕草稿。日语会在对应词组上方显示假名；新增字幕烧录使用 H.264 重新编码，保持源分辨率。本地文件的外挂字幕不会自动带入。

## 字幕审核与歌词母本

1. 勾选自动字幕后制作视频，程序分离原始人声并在本地识别，随后打开字幕编辑器。便携包内置 `turbo`；源码运行首次下载约 1.6 GB。可另选 `large-v3`（约 3.1 GB）或 `small`（约 484 MB），首次使用下载。GPU 优先，CUDA 不可用时使用 CPU；显存不足会报错。下载及缓存有 SHA-256 校验。
2. 在“校时与审核”查看波形，点击定位、拖动黄色起止边界，或播放时打点。支持当前行循环试听、多选平移、按文字光标拆句、合并相邻行。假名写作 `{漢字|かんじ}`，支持 `{未来|あした}` 等特殊读法，需人工核对。
3. 在“歌词 API 设置”填写自己的 `api-token`、模型和服务地址。支持 Qwen、OpenAI、Gemini 联网检索；DeepSeek 用另一家已配置的搜索服务取得结果后整理。歌名与歌手会发送给服务，可能产生 API 费用。音视频识别在本地完成。
4. 在“歌词母本”输入准确歌名和歌手，点击“联网检索”，也可从萌娘百科链接或 UTF-8 TXT 导入。核对演唱版本、全文和换行后，点击“确认版本并对齐导入”；母本每个非空行生成一条字幕，使用本地模型对齐原始人声，替换前自动备份并全部恢复待审核。也可选中文字只替换当前行。服务可能只提供部分歌词，母本完整性由用户确认。
5. 用“通过并下一条”连续审核，或 Ctrl / Shift 多选后批量通过。进度与可读性提示辅助检查；修改文字、时间或注音会撤销该行审核。支持撤销/重做，每 15 秒保存独立恢复草稿。
6. 在“画面样式”调整字号、底距、扫色、下一句及起唱倒计时，查看 16:9 位置预览。扫色按句内时间匀速推进，逐字准确时间仍需后续对齐。全部审核后导出 MP4 或 ASS / SRT / LRC。通过“打开字幕工程”可继续维护。

快捷键：`Ctrl+S` 保存，`Ctrl+Z` 撤销，`Ctrl+Shift+Z` 重做，`Ctrl+空格` 播放/暂停，`Ctrl+[` / `Ctrl+]` 起止打点，`Ctrl+Enter` 通过并下一条。

输出目录中保存独立的字幕工程文件夹：`subtitles.json`、原始视频、处理音轨和试听原声。编辑进度和歌词来源可重复维护，工程占用的媒体空间需用户管理。关闭编辑器时可保存或放弃改动。普通任务的临时工作目录仍自动清理。

源码运行时，API 配置保存在工程内 `.local/lyrics-api.dat`，由 `.gitignore` 排除；首次读取时可沿用 `%LOCALAPPDATA%\BiliKTV\lyrics-api.dat` 的已有配置，保存后使用工程本地配置。便携包继续使用该用户目录。两种配置均按当前 Windows 用户 DPAPI 加密，密钥不写入字幕工程。Qwen 默认使用北京地域 DashScope 原生接口；不同地域的 key 需要匹配相应地址。OpenAI 需要 API key，ChatGPT 订阅与 API 额度分别管理。Gemini 的 Google 搜索建议随完整检索结果在浏览器中展示。

本地模型调研、API 协议来源、JSON 格式与操作说明见 [SUBTITLES.md](SUBTITLES.md)；完整需求、本次交付和后续路线见 [SUBTITLE_REQUIREMENTS.md](SUBTITLE_REQUIREMENTS.md)。

男女声分离采用专用 BS Roformer 模型，流程是“伴奏／人声分离 → 男／女人声分离 → 伴奏与保留人声混音”。这是实验性声学分离，合唱、假声、相近音色可能串音，不能保证完全消除。它不是按基频阈值判断性别。

## 新机器安装

```powershell
git clone --recurse-submodules https://github.com/DogTwoMey/bili-ktv.git D:\bili-ktv
cd D:\bili-ktv
.\setup.ps1
.\start.cmd
```

需有此私有仓库的访问权限、Git、[uv](https://docs.astral.sh/uv/getting-started/installation/) 和可访问 GitHub/NuGet 的网络。安装脚本在工程内创建 `.venv` 和 `.dotnet`，不改动原来的 UVR 或 DownKyi 安装。Python 3.12、.NET 10，Python 依赖完整版本见 `requirements.lock`。

首次分离会下载缺少的模型；若本机存在 UVR 的 `UVR-MDX-NET-Inst_HQ_3.onnx` 则先复制复用。普通模型约 67 MB，男女声模型约 527 MB。权重有 SHA-256 校验，下载中断使用 `.part` 文件，下次可恢复。默认优先使用 NVIDIA CUDA，男女声模型和前置人声分离均使用 GPU；CUDA 不可用时自动使用 CPU。GPU 显存不足或推理错误会明确报错，可在界面取消。

## 架构与凭据边界

```text
Tkinter 桌面界面
  ├─ 私有 stdin/stdout 管道 → .NET 桥接 → DownKyi Bilibili API
  │                                      └─ DPAPI 加密 Cookie 存储 + 内存 provider
  └─ 本地媒体 → audio-separator / UVR 模型 → FFmpeg → MP4
```

- `bridge/` 引用 submodule 中真实的 DownKyi Core 和 Infrastructure：复用二维码登录会话、回调校验、视频信息、WBI 签名与播放地址解析；没有复制 B 站 API 实现。
- 使用独立的加密 Cookie 文件，不读取已有 DownKyi/浏览器的账号凭据。网络失败时保留缓存；经验证失效或主动退出时清除。
- 二维码只在内存生成并显示。Cookie 仅写入用户目录中的加密会话文件；refresh token、扫码密钥和带签名媒体 URL 不写入配置、日志、命令行或 Git。Cookie、refresh token 和媒体 URL 不返回桌面；桌面只接收登录状态及显示二维码所需的临时扫码地址。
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

测试包含分享解析、短链接边界、Windows 文件名、取消、-6 至 +6 每档半音的实际音高、输出时长、原始视频流 SHA-256 一致性，以及桥接协议。需要登录的高清权限和不同作品的分离听感必须人工实测。网络错误或 B 站风控会明确返回失败，不伪装为成功。

来源与许可见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)。

## 制作 Windows 二进制发布包

在已运行过 `setup.ps1` 的 Windows x64 开发机上执行：

```powershell
.\build-release.ps1
# 可选：为另一版本指定新的目录，现有发布包不会被覆盖
.\build-release.ps1 -Version 0.4.0 -OutputDirectory D:\BiliKTV-Releases
```

默认输出 `dist/BiliKTV-0.4.0-win-x64.zip`、同名解压目录和 `.zip.sha256`。CUDA 完整包超过 GitHub 单附件大小限制时，会额外生成 `.zip.001` 等分卷、`Extract-BiliKTV.ps1` 和 `Extract-BiliKTV.cmd`。从 Release 下载全部分卷与两个解压脚本到同一空目录，双击 `Extract-BiliKTV.cmd`，脚本会合并、验证 SHA-256 并解压。接收者完整解压后双击 `BiliKTV.exe` 即可，不需要安装 Python、.NET、UVR、FFmpeg 或 CUDA。发布目标为 Windows 10/11 x64；不支持 32 位 Windows，也没有单独提供 ARM64 原生包。

包内包含自包含的 .NET 桥接、完整 CPython 3.12 和 Tcl/Tk、锁定版本的 Python 依赖、FFmpeg、应用本地 VC/TBB 运行库、两个人声分离模型及元数据，以及默认 Whisper turbo 字幕模型。内置 CUDA 13、cuDNN、GPU 版 PyTorch 和 ONNX Runtime。默认 GPU 优先；目标机器仅需兼容 CUDA 13 的 NVIDIA 驱动，无需安装 CUDA Toolkit。无可用 CUDA 时自动回退 CPU，本地视频处理及默认字幕生成无需联网。B 站登录、解析和下载、歌词母本 API 检索仍需联网。

发布脚本会在全新目录按锁文件安装依赖，审计所有 PE 文件的 DLL 导入，迁移到含中文和空格的路径，通过真实 `BiliKTV.exe` 验证独立运行环境、界面、桥接、模型校验，以及四种模式的离线视频导出。完整验证还会隐藏 GPU，重复验证 CPU 回退；GPU 验证检查两阶段实际模型设备和 CUDA DLL 的包内加载路径。验证时移除开发环境 PATH，禁用 Python 的网络连接，并确认关键 VC/TBB DLL 实际来自发布包。默认任何环节失败都不发布 ZIP；`-QuickVerify` 仅用于开发迭代，会跳过模型实际推理，不能替代正式完整验证。

便携包的临时文件和计算缓存位于 `%LOCALAPPDATA%\BiliKTV`，默认成品放在用户的 `Videos\BiliKTV`。无需写入程序目录。包里带有 `release.json` 构建来源、`verification.json` 实测报告、`SHA256SUMS.json` 文件校验表、许可证和本工程及两个 submodule 的源码快照；不复制登录态、开发缓存或用户媒体。

构建机需具备完整版 CPython 3.12（含 Tcl/Tk）、.NET 10 SDK、Git、uv 和当前 Microsoft Visual C++ x64 运行库；通常运行现有项目的机器已具备这些条件。构建过程中可能从官方软件包源下载缺少的依赖或模型。发布包未做代码签名；系统和硬件兼容性仍应在目标 Windows 10/11 机器上验收。Windows 的厂商支持期限与软件能够运行是不同的范围。

## 实测速度

《珊瑚海》同一份 30 秒人声音轨，CPU / GPU 各三次的男女声分离中位耗时为 152.67 / 20.70 秒，RTX 5070 Laptop 上约加速 7.38 倍。测试范围与复现方法见 [BENCHMARK.md](BENCHMARK.md)。

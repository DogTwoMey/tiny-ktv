# 模型下载与离线包

设置页的“本地模型”按能力展示模型。有固定资产清单的模型提供主动下载、缓存校验、进度、取消与重试，并单独显示 Web 推理接入和实验验证状态。仅有资料链接的候选供调研查看。下载在处理主机执行，关闭浏览器后继续；停止工作室会取消任务并保留 `.part` 文件，重新启动后点击“继续下载”。网络请求有超时，取消遇到正在建立连接或等待响应时可能稍后完成。

核心环境可提前下载模型，无需先加载 PyTorch。实际执行自动分离、识别、对齐仍需要主机安装 AI 组件。源码运行包使用解压目录中的 `.models`；模型不是手机浏览器缓存。

## 可准备的资源

| ID | 用途 | 内容 |
| --- | --- | --- |
| `vocal` | 人声与伴奏分离 | 约 66.8 MB 权重及固定版本的下载目录、MDX / VR 配置 |
| `gender` | 男女声分离 | 包含 `vocal`，另加约 527 MB 权重与 RoFormer YAML；已有文件复用 |
| `3dspeaker-timbre` | 同性别多演唱者音色区分（默认推荐） | 约 99.7 MB 双 ONNX 权重（`ERes2NetV2` + `CAM++`），用于同性别盲聚类与多参考声线匹配 |
| `small` | 轻量歌词识别与对齐 | Whisper Small，约 484 MB |
| `turbo` | 默认歌词识别与对齐 | Whisper Turbo，约 1.62 GB |
| `large-v3` | 大型歌词识别与对齐 | Whisper Large v3，约 3.09 GB |
| `kana` | 原生高级字幕工具的日语声学校验 | 约 632 MB 权重及编码器配置 |
| `sony-singer-identity` | 多参考声线匹配备选（BYOL） | 约 39.0 MB 44.1 kHz TorchScript 权重 |

界面以 MiB / GiB 显示实际字节数，表格使用十进制 MB / GB。文件清单、主备下载源 URL、字节数和 SHA-256 集中在 `biliktv/core/models.py`。对于托管于 Hugging Face 固定 Commit 的模型（含 `3dspeaker-timbre`、`kana`、`sony-singer-identity`），下载器内置 `huggingface.co` 官方直链与 `hf-mirror.com` 镜像自动故障切换（同时支持通过环境变量 `BILIKTV_HF_ENDPOINT` 指定自定义 HTTPS 镜像前缀），所有候选源均强制执行相同的字节长度与 SHA-256 完整性校验。发布前可执行以下命令一键巡检全部远端下载源可用性：

```powershell
.\.venv\Scripts\python.exe -m biliktv.core.models verify-sources
```

“已缓存，待校验”只表示文件大小匹配；点击“校验文件”后才核对全部 SHA-256 并显示“已校验”。重启后可重新校验。校验失败时从固定上游重新下载，完整文件只在校验成功后原子替换。界面总缓存大小对共享文件去重，单项大小则包含该功能所需的全部模型与配置。

## 声线研究模型

以下配置可在设置页查看来源、许可、资产大小与缓存状态，并按功能选择模型。它们的 Web 角色提取推理入口均待接入；“已做实验验证”表示完成过本地实验，七角色完整分离质量仍待验收。QuarkAudio-UniSE 已于 2026-09-29 完成真实 CUDA 推理，其七／六角色短片段波形保真验证未通过。详见[提瓦特分离实验](TEYVAT_SEPARATION_EXPERIMENT.md)、[布虎记分离实验](BUHU_SEPARATION_EXPERIMENT.md)与[Quark 实测](D:/bili-ktv/.work/multisong-voices/quark-inference/README.md)。

| 功能组 | 工程模型 ID |
| --- | --- |
| 参考声线提取 | `usef-tfgridnet-wsj0`、`usef-tfgridnet-wham`、`usef-tfgridnet-whamr`、`ps4`、`wesep-ecapa`、`auk-flash`、`quarkaudio-unise` |
| 多声线分离 | `unmixx`、`medleyvox`、`mossformer2-ss16k`、`sepformer-libri3mix`、`duet-diffusion` |
| 声纹匹配 | `campplus`、`eres2netv2`、`wespeaker-cnceleb`、`ecapa-tdnn512` |

页面默认选择多声线分离的 **UNMIXX** 与参考声线提取的 **WeSep ECAPA-BSRNN 官方权重**，下拉选项标注“默认”。依据截至 2026-09-24 的两曲实验，UNMIXX 在已完成共同跨句最终测试的匿名分离模型中表现较好；WeSep 在固定参考身份的两曲验证中整体优于已测试的 USEF 公开权重。两类评分条件分别比较，完整角色分轨均未通过验收。手动选择可切换其他模型；这些默认项用于模型管理页面，Web 推理接入状态单独显示。

声纹模型用于角色身份匹配，输出角色音轨还需要分离流程。WeSep 当前准备的是固定归档，后续适配需要解包；Duet 的公开权重下载需要 Google Drive 确认，主动下载暂不可用，页面单独显示原因，已有完整缓存仍可离线打包迁移。各模型的依赖、采样率和参考音频约定由后续推理适配处理，安装基础 AI 依赖不会自动完成研究模型接入。

API `/api/capabilities` 的 `status`、`installed`、`verified` 只描述文件；`runtime_status` 描述 Web 推理是否接入，`validation_status` 描述实验阶段，`download_available` 控制下载可用性。模型 ID 是固定允许列表，客户端不能指定任意下载地址或缓存路径。研究资产在源码模式使用 `.models`，便携模式优先复用完整随包资产，否则写入用户数据目录的 `.models`。工程配置随源码包一起发布，运行时无需实验目录。

许可信息分别记录代码、权重及依赖模型的限制，不能从 BiliKTV 的许可推导第三方权重许可。USEF 为 CC-BY-NC-4.0；Quark 的组件包含非商业和相同方式共享条款，且 UniSE 权重许可尚待明确。准备模型文件不会改变这些使用条件。

## 独立模型包

联网主机先在设置页下载所需模型，或从程序根目录执行以下命令。Windows 使用包内 `.venv\Scripts\python.exe`；macOS / Linux 将其替换成 `.venv/bin/python`。

```powershell
.\.venv\Scripts\python.exe -m biliktv.model_downloads download vocal
.\.venv\Scripts\python.exe -m biliktv.model_downloads pack vocal BiliKTV-model-vocal.zip
```

第二条命令从已校验缓存生成独立 ZIP 和同名 `.sha256`，不会联网补齐文件，不会覆盖已有 ZIP。替换 `vocal` 可以生成其他功能模型包。男女声包已经包含人声分离模型，不必再传一份人声包。

将 ZIP 与校验文件复制到离线主机。可以先使用 `Get-FileHash`（Windows）、`shasum -a 256`（macOS）或 `sha256sum`（Linux）核对整个 ZIP，再在目标程序根目录导入：

```powershell
.\.venv\Scripts\python.exe -m biliktv.model_downloads unpack BiliKTV-model-vocal.zip
```

导入完全离线，先核对包内所有文件的大小与内置 SHA-256，再安装。清单内的 URL 不会被执行；未知文件、重复文件、符号链接、超额文件和不匹配的权重会被拒绝。导入时会使用临时磁盘空间，大致为模型文件总量加当前正在安装的一个文件。

模型包格式为 `MODEL_PACK.json` 加 `.models/` 下的允许文件；不包含 Python、CUDA、用户配置、凭证、工程或媒体。模型权重可跨平台传递，运行依赖仍需按处理主机平台安装，GPU 驱动属于系统环境。离线主机应事先完成环境准备。

本工具支持个人设备间迁移；公开重新分发第三方模型前应保留对应许可证和作者要求的声明。模型包记录来源与摘要，应用程序的许可证不替代权重许可证；UVR / 男女声等具体权重的公开再分发许可需要单独确认。应用 Release 与模型包可独立更新，导入端仅接受当前内置清单认可的版本。

## 网络与任务行为

下载使用应用进程环境中的标准 HTTP / HTTPS 代理配置，下载源由程序固定，不接受浏览器提交任意 URL 或写入路径。权重来自上游 GitHub、OpenAI Whisper 下载源或 Hugging Face；服务器上游不可达时可以在另一台联网设备准备模型包。

一个工作室同时运行一个主动下载任务。下载器通过操作系统文件锁与推理子进程、离线导入协调，进程退出后锁自动释放。媒体推理依旧串行使用计算资源，下载任务本身不启动 GPU 推理。任务失败时可以重试，完成校验的已有文件会复用。

## 验证

`tests/test_model_downloads.py` 使用本地 HTTP 服务器验证 Range 续传、取消、同体积损坏修复、下载互斥、鉴权、无 AI 依赖准备、共享文件去重、状态重启、离线包往返与恶意包拒绝；不需要访问模型上游。真实上游下载与界面验收记录见 `docs/MODEL_VALIDATION.md`。

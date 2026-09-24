# AuK-Flash：12 GB 本地歌声分离可行性核查

更新：2026-09-24。**完整 AuK 已在本机 CUDA 完成单唱控制及双曲八例评测，但四例双人目标提取均未通过。** Qwen 与 DiT 使用经哈希核验的独立文件映射副本，保留原权重精度和采样。此前三次控制因 commit 余量不足而终止；最新成功与这些历史记录分别保存。官方 VAE 已在本机 CUDA 完成四个单唱编解码控制，但这不能证明可以正确分离六声部或七声部歌声。

## 本机 VAE 控制结果

已按官方 SHA-256 校验 637,322,604 字节的 VAE 权重，1,137 个键及其形状全部匹配。使用 RTX 5070 Laptop、Torch 2.14.0+cu130、FP32，沿用官方随机编码、归一化和解码路径，种子固定为 20260924。四段输入来自已冻结的双曲控制清单，每段 2 秒、24 kHz、单声道；没有运行 Qwen 或 DiT。

| 原歌曲与角色 | 编解码后 SI-SDR | 时长误差 | 相关延迟诊断 |
|---|---:|---:|---:|
| 提瓦特民谣·丝柯克 | 9.969 dB | 0 ms | 0 ms |
| 提瓦特民谣·嘉明 | 8.600 dB | 0 ms | 0 ms |
| 布虎记·言和 | 12.285 dB | 0 ms | 0 ms |
| 布虎记·乐正绫 | 9.492 dB | 0 ms | 0 ms |

四个输出均为有限值，48000 样本；本进程 PyTorch 显存峰值 **1228.20 MiB**。记录的模型加载与四例循环耗时 2.102 秒，不含首次文件哈希和进程导入。主评分不移动输出时间；延迟搜索只作诊断。结果表明这些短片段的编解码没有整体时间偏移，但存在波形失真，尚未作人工听感验收，也不能据此认定原唱身份、歌词或音高完全保持。

[GPU 原始收据与四个 WAV](D:/bili-ktv/.work/teyvat-voices/auk-audit/vae-roundtrip-2/receipt.json) · [CPU 重评指标](D:/bili-ktv/.work/teyvat-voices/auk-audit/vae-roundtrip-2/metrics.json) · [独立复核](D:/bili-ktv/.work/teyvat-voices/auk-audit/vae-review.json) · [控制脚本](D:/bili-ktv/.work/teyvat-voices/auk-audit/vae_roundtrip.py) · [固定八例清单](D:/bili-ktv/.work/multisong-voices/auk-benchmark/manifest.json)。原 GPU 收据保留不变；单唱控制的重评只报告保真度，移除了输入自比产生的无意义 improvement。独立投影公式复算四例 SI-SDR 的最大误差为 1.78×10⁻¹⁵ dB。

## 固定版本与显存证据

源码固定为 [`Tencent-Hunyuan/AuK@944895c9914d569729421c8a435a2692da371ef3`](https://github.com/Tencent-Hunyuan/AuK/tree/944895c9914d569729421c8a435a2692da371ef3)，提交于 2026-09-22。当前 [`infer_auk.py`](https://github.com/Tencent-Hunyuan/AuK/blob/944895c9914d569729421c8a435a2692da371ef3/src/auk/infer/infer_auk.py) 加载 `Qwen2_5OmniThinkerForConditionalGeneration`，并在 CPU 加载后删除视觉塔；没有实例化 Talker 或 token2wav。

按模型公开配置、Transformers 4.57.6 在 `meta` 设备构造后核算：Thinker 原有 4,703,464,448 参数，删除视觉塔 668,684,288 参数，留下 **4,034,780,160 参数，即 7.5154 GiB BF16 权重**。音频位置编码及 RoPE 缓冲仍保留 FP32。检查结束时 `torch.cuda.is_initialized()` 为 false；这不是一次推理测试。DiT/fusion 使用 FP32，VAE 也为 FP32；DiT 与 VAE 文件分别约 5.702、0.594 GiB，文件体积只近似权重存储，不能代替激活及缓存峰值。

9 月 16 日合并的 [PR #19](https://github.com/Tencent-Hunyuan/AuK/pull/19) 修复了整模型 FP32 转换意外把 Qwen BF16 权重翻倍的问题。PR 作者在 **H20 96 GB、PyTorch 2.7/CUDA 12.6** 上报告：开启 CPU offload 的运行峰值从约 17 降到约 **10.5 GiB**；不卸载约 18 GiB。README 的 16.98 GiB 表沿用旧测量，不能作为当前版本的 12 GB 否定证据。这些测量来自外部 PR，完整逐例运行记录没有随仓库提供，**不是本机 RTX 5070 的观察结果**。

代码审查显示 `cpu_offload=True` 时 Qwen 与 DiT 在 CPU 初始化，只有 VAE 先放 GPU。推理阶段为 VAE 编码 → Qwen 编码 → Qwen 回 CPU、DiT 上 GPU → DiT 回 CPU、VAE 解码。Accelerate 的前向 hook 在搬入当前模块前卸载前一模块。因此推断该路径可规避“整网同时上 GPU”的 13.97 GiB 加载峰值；不能把 PR 的这个加载数字当成 offload 初始化下限。单个阶段仍有模型权重、激活、自动精度转换缓存与 CUDA 工作区；**7.515 GiB 编码器权重也不是整个任务的显存峰值**。

早期静态核查的资源快照：GPU 总 12,231 MiB，其他使用 1,973 MiB，空闲 9,998 MiB（9.764 GiB）；系统 RAM 总 31.435 GiB、当时可用 11.340 GiB。当时空闲显存低于外部约 10.5 GiB 的观察值，主机可用物理内存也少于 Qwen+DiT+VAE 的约 13.8 GiB 静态体积，尚有 CPU 暂存与加载开销。该快照不能代替后续各次运行收据；物理 12 GB 容量允许研究，**容量本身不足以保证直接成功**。没有关闭其他进程或自动回退到 CPU 推理。

## Windows 与依赖

DiT 的推理初始化强制 `attn_backend="torch"`，实现调用 PyTorch `scaled_dot_product_attention`。Qwen 以本机已安装 Transformers 4.57.6 做 `meta` 架构检查时，文本/音频后端均自动选中 `sdpa`。VAE 使用 PyTorch 模块，**核心推理没有必须编译第三方 FlashAttention 的要求**；当前 Windows CUDA 实测已覆盖完整 AuK 的一个单唱控制。

官方 [`pyproject.toml`](https://github.com/Tencent-Hunyuan/AuK/blob/944895c9914d569729421c8a435a2692da371ef3/pyproject.toml) 约束 Torch/TorchAudio 2.7、TorchVision 0.22 和 Transformers 4.x。本次复用项目现有 Torch **2.14.0+cu130**、Transformers **4.57.6**，将所缺的小型依赖放入实验目录 `vendor`，没有改动项目环境的依赖版本。完整模型导入和 `meta` 构造通过，VAE CUDA 控制通过；Qwen/DiT 已通过当前短单唱控制，长片段和声线提取仍需各自检验。官方约束版本与当前环境的差异保留在运行记录中，不能把静态构造通过当成整网兼容证明。

## 必要公开文件与许可

- [AuK-Flash](https://huggingface.co/tencent/AuK-Flash/tree/575b92f0895f75180bf2cbd35f2e176c5732b8ed)，revision `575b92f0895f75180bf2cbd35f2e176c5732b8ed`，公开、ungated、MIT。
- [Qwen2.5-Omni-3B](https://huggingface.co/Qwen/Qwen2.5-Omni-3B/tree/f75b40e3da2003cdd6e1829b1f420ca70797c34e)，revision `f75b40e3da2003cdd6e1829b1f420ca70797c34e`，公开、ungated；其 [Qwen Research License](https://huggingface.co/Qwen/Qwen2.5-Omni-3B/blob/f75b40e3da2003cdd6e1829b1f420ca70797c34e/LICENSE) 只授权研究/评估等非商业用途，商业使用需另获许可。AuK 的 MIT 不能覆盖该编码器限制。

| 文件 | 精确字节数 | 官方 LFS SHA-256 |
|---|---:|---|
| auk_flash.safetensors | 6,122,209,092 | `9b3ec1400a9ebcc87ee540ebfad0aeeb08e4f210149e190b1469fd8eeb977fe4` |
| vae.safetensors | 637,322,604 | `0f5857fd0d6b916d161c73fef433e0ccb42484a2dad3aa08e8a51975e29a0645` |
| model-00001-of-00003.safetensors | 4,994,850,880 | `349972cebff443030e9e96e1e930d7230979c6961cf046fa29fc580e4bcf49a6` |
| model-00002-of-00003.safetensors | 4,999,787,448 | `b29a76dfefb3aa33a5bd0faa19c681d039a44de57223653ea0e933df728c6d8c` |
| model-00003-of-00003.safetensors | 1,978,024,880 | `8f2138170a87ec604b53232491a96d6dcf19e0724aca37e69aace143e508b170` |

标准完整快照路线的五份权重合计 **18,732,194,904 字节（17.4457 GiB）**；再加配置、tokenizer、索引等运行文件共 **18,748,331,716 字节**，不含源码、许可证、文档与 Python/CUDA 依赖。Qwen 第三分片只有 Talker/token2wav；当前 AuK 不使用这些模块，但标准原始索引/加载流程仍列出三分片。跳过分片需要经审计的 Thinker 独立导出或修改索引，未在本轮验证，不把潜在裁剪后的下载量称为现成官方方案。

精确 URL、全部文件大小、Git blob SHA-1/LFS SHA-256 保存在 `.work/teyvat-voices/auk-audit/download-manifest.json`。**全部 17 个文件、18,748,331,716 字节已完成校验**，获取收据 `status=complete`，下载进程退出 0。[获取和资源保护记录](D:/bili-ktv/.work/teyvat-voices/auk-audit/RUNTIME_HANDOFF.md)。

前三次控制均保留独立收据与日志，没有生成完整 AuK WAV。保护器每秒检查一次，触发点的可用 commit 是采样值，并非精确峰值。

| 加载方式 | 保护器运行时间 | 终止阶段 | 触发时可用 commit | 收据 |
|---|---:|---|---:|---|
| 官方加载 | 10.016 秒 | DiT 构造，尚未完成加载 | 592,302,080 B | [原始记录](D:/bili-ktv/.work/teyvat-voices/auk-audit/resource-guard-receipt.json) |
| 标准 `pread` + Flux meta/assign | 18.016 秒 | 加载阶段 | 1,870,508,032 B | [streamed 记录](D:/bili-ktv/.work/teyvat-voices/auk-audit/streamed-control/resource-guard-receipt.json) |
| Qwen/VAE `pread` + DiT 独立文件映射 | 27.016 秒 | 单唱生成阶段 | 1,136,144,384 B | [mapped 记录](D:/bili-ktv/.work/teyvat-voices/auk-audit/mapped-control/resource-guard-receipt.json) |

CPU 对照发现：默认 `mmap` 打开一个 4,994,850,880 字节 Qwen 分片使进程 private commit 增加 5,004,640,256 字节；标准 `pread` 首次仅增加 561,152 字节，三个小张量与原文件对应字节完全相同。[实际读取对照](D:/bili-ktv/.work/teyvat-voices/auk-audit/pread-probe.json)。这与 Windows 对 copy-on-write 映射预留整个视图提交量的机制一致。[Microsoft 文档](https://learn.microsoft.com/en-us/windows/win32/api/memoryapi/nf-memoryapi-mapviewoffile)。`pread` 避免这笔整文件预留，但读取出的真实 CPU 权重仍占内存，第二次运行仍触发保护。

CPU meta 审计确认 420 个非 Qwen 张量的键、形状和 FP32 dtype 全部匹配；持久 buffer 有对应 checkpoint 键，无需要额外物化的非持久 buffer。[meta 检查](D:/bili-ktv/.work/teyvat-voices/auk-audit/meta-assign-review.json)。另一个 256 MiB 临时文件 CPU 探针验证了共享文件映射与私有映射的提交量差异；它只证明存储机制，不证明整网运行。[映射探针](D:/bili-ktv/.work/teyvat-voices/auk-audit/shared-map-probe.json)。

第三次适配使用经原 SHA-256 校验的独立 DiT 副本，保留原 FP32 权重、网络与采样过程。加载耗时 **15.817 秒**，420 个张量赋值完成、无 meta 遗留，AuK/VAE 键与形状检查通过；进入 `generating_single_control` 后触发保护，子进程退出 1，未产生输出。[第三次 worker 收据](D:/bili-ktv/.work/teyvat-voices/auk-audit/mapped-control/receipt.json)。随后 Qwen 全状态文件映射完成了下述完整单唱控制。

## 完整 AuK 单唱控制与双曲提取评测

`fully-mapped-control/receipt.json` 为 `completed_control`，父进程退出 0。输出为 24 kHz 单声道 FLOAT、48000 样本，全部有限，原幅值峰值 0.176709，RMS 0.037581。丝柯克控制的未对齐 SI-SDR 为 **8.53634 dB**；这是保真度指标，尚非身份提取结果。模型生成耗时 **12.461 秒**，整个 worker 56.053 秒；生成期间 PyTorch 分配峰值 **8.481 GiB**、保留峰值约 8.799 GiB。

适配保留 924 个 Qwen BF16 状态张量（8,069,560,320 B）及 38 个实际非持久缓冲，DiT/fusion 保留 420 个 FP32 张量。Qwen/DiT 各完成两次 CPU 文件映射恢复；生成后 DiT 与三份 Qwen 副本 SHA-256 均与官方值一致。原模型文件及 23 个官方源码文件未改。映射会使用系统文件缓存，成功的短控制不能推断长曲的峰值或质量。

[完整控制收据](D:/bili-ktv/.work/teyvat-voices/auk-audit/fully-mapped-control/receipt.json) · [试听输出](D:/bili-ktv/.work/teyvat-voices/auk-audit/fully-mapped-control/skirk.wav) · [meta 与小张量核验](D:/bili-ktv/.work/teyvat-voices/auk-audit/fully-mapped-control/preflight.json)。

首个双参考入口在 GPU 导入前因 Windows 虚拟环境启动器使父 PID 多一层而拒绝执行，记录在 `auk-benchmark/fully-mapped-results`，没有调用模型。新的入口使用 [Windows Job Object](https://learn.microsoft.com/en-us/windows/win32/api/jobapi2/nf-jobapi2-createjobobjectw) 监管启动器和真实 worker；worker 在加载前确认自己属于指定 Job。两个真实轻量进程测试分别验证显式终止与关闭 Job 均结束启动器和实际 worker，证据为 `windows-job-guard-probe.json`。此前三次失败仅有启动器句柄退出证据，不能据此声称当时已独立证明全部后代退出；新实验使用经实测的进程树监管。

八例冻结双曲测试使用 `auk-benchmark/fully-mapped-results-job` 独立输出路径，900 秒上限与 2 GiB commit 保护。它只在完整单唱控制成功、适配器哈希及输入哈希一致时运行。本轮全部八例完成，worker 72.860 秒，Job 保护器 76.031 秒退出 0。八例分配显存峰值为 9,675,251,712 B（9.011 GiB）。四个双人提取的改善均为负，七角色整曲音轨尚未验收。

| 歌曲 / 目标 | 单唱 SI-SDR | 双人 SI-SDR | 相对混音改善 |
|---|---:|---:|---:|
| 提瓦特民谣 / 丝柯克 | 9.690 dB | -1.648 dB | -1.554 dB |
| 提瓦特民谣 / 嘉明 | 6.143 dB | -6.283 dB | -6.159 dB |
| 布虎记 / 言和 | 10.995 dB | -0.943 dB | -1.116 dB |
| 布虎记 / 乐正绫 | 7.954 dB | -2.015 dB | -2.180 dB |

四个输出的双源投影显示其他声线仍有明显能量；目标对另一源的投影能量比分别约 +0.059、−3.949、+0.619、−0.603 dB。该投影只是泄漏诊断。WAV 哈希、格式和 12 个 SI-SDR/改善数值使用独立公式复核，最大误差 3.55e−15 dB；没有进行人工听感验收。固定双音频参考提示尚未证明有效，因此不把这一配置直接用于整曲七轨。

[八例逐项试听与全部证据](D:/bili-ktv/output/voice-separation-review/auk-reference.md)。

## 目标选择、最小调用与验收边界

官方 [Cookbook](https://github.com/Tencent-Hunyuan/AuK/blob/944895c9914d569729421c8a435a2692da371ef3/docs/COOKBOOK.md) 的 TSE 是以说话内容指认目标；Speech Separation 以开始说话顺序指认目标。Music Separation 的例子是从伴奏中提取所有歌声，没有证明能拆开六个同时唱同一句的歌手。

消息可携带多个 audio，Qwen 的多模态处理器会处理全部音频；但 `extract_audio_path()` 只选择第一个 user audio 给 VAE，或由 `generate(audio=...)` 显式指定一个 VAE 参考。因此“混合音频+独立身份参考”在结构上可以送入编码器，**未见官方双音频身份 TSE 示例、训练语义契约或准确率证据**。CLI 也只有一个 `--audio`。两个输入被接受不等于模型会按第二段身份正确提取第一段。

已执行的三个一次性入口分别为 `run_guarded.py`、`run_streamed_guarded.py`、`run_mapped_guarded.py`，均位于 `.work/teyvat-voices/auk-audit`，已有终态收据，不能作为新的尝试入口。三次均使用本地 Flash/Qwen、`device="cuda:0", dtype="bf16", cpu_offload=True`，控制素材固定为 2 秒丝柯克单唱。Flash 锁定四步、CFG=0，种子固定为 20260924；只有实际成功时才保存原幅值 FLOAT WAV。父进程在系统可用 commit 低于 2 GiB 或超过 600 秒时终止自己创建的子进程，并记录终态；CUDA 失败不会转为 CPU 推理。下一次实验须使用独立收据路径，并先核验具体适配，不能删除既有收据来重跑。

后续双音频身份诊断已冻结八例：丝柯克、嘉明、言和、乐正绫各一个单唱控制和一个双声部目标提取，独立参考不与待分离片段重叠。它采用实验性的“源音频 + 身份参考”指令，明确记录官方尚未证明该用法；从同一时刻开始的合成混合也不适合用“第一个开口”验证身份。执行时记录加载和推理峰值、耗时、有限值、完整时长的未对齐评分，再检查串音、音高节奏、歌词及听感。AuK 是潜空间生成/编辑模型，VAE 编解码与扩散重新生成波形；生成可播放音频不是原角色声轨恢复的验收。

这八例及首次单唱控制已用实际 `process_mm_info` 做音频前处理检查：17 个数组均为 16 kHz、32000 样本、有限非零值，源音频与参考音频顺序正确；与独立 SoundFile 读取、SoXR HQ 重采样的逐元素最大差为零。检查未加载 tokenizer 或模型，CUDA 未初始化，因此尚未验证处理器 token 与音频的绑定及双音频条件语义。[前端检查收据](D:/bili-ktv/.work/multisong-voices/auk-benchmark/audio-frontend-preflight.json)。

仍未解决：本机资源余量与 Windows 实际运行、双音频参考身份约束、同句合唱下的角色选择、六/七声部同时分离、歌曲音色/节奏保真、全曲长音频一致性，以及商业产品采用 Qwen 编码器的许可。本轮没有将任何这些事项记为完成。

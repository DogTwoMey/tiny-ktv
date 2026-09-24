# KTV 功能模型选型调研

核查日期：2026-09-21。范围：伴奏与声部分离、歌声识别、逐字对齐、跨平台推理、旋律与练唱。以下性能数字来自所链接的上游资料；本次未对候选模型进行同歌曲、同设备的效果或速度基准，不能当作 BiliKTV 的实测结论。

## 建议顺序

1. **歌声识别与逐字时间：评测 Qwen3-ASR-0.6B / 1.7B + Qwen3-ForcedAligner-0.6B。** 上游明确包含清唱及带伴奏歌曲，且支持中文、日语；识别与已知歌词对齐应分别评估。
2. **现有 Whisper 加速：评测 faster-whisper。** 保留已有字幕结构和校对流程，比较同一权重的 FP16 / INT8；这是推理引擎选项。
3. **更干净的伴奏：评测有明确来源和权重许可的 Mel-Band RoFormer。** 从单一确定的 checkpoint 开始，与当前 UVR MDX 对比；男女声分离继续单独评估。
4. **Mac 与未来端侧：评测 whisper.cpp 的 Metal / Core ML 路线。** 主机架构已分离，但移动端原生推理仍是独立产品工作。
5. **乐队分轨与练唱扩展：评测具备适用权重许可的多轨模型，以及 Basic Pitch、torchcrepe。** Demucs 可保留为研究比较项，官方预训练权重需要先解决用途许可。

上述顺序是结合当前代码和产品目标的工程判断。本轮实现模型分发及调研，候选模型尚未进入运行清单或改变默认推理行为。

## 候选比较

| 方向 | 候选与依据 | 可能收益 | 代价、边界与许可证核查 |
| --- | --- | --- | --- |
| 歌声识别 | [Qwen3-ASR](https://github.com/QwenLM/Qwen3-ASR)，0.6B / 1.7B | 官方列出 30 种语言、22 种中文方言，输入类型涵盖歌声和带背景音乐歌曲 | 新依赖应使用隔离环境；官方吞吐指标包含大批量服务条件，不能用作单机单首歌耗时。官方模型卡标记 Apache-2.0。需实测假声、长音、日语注音及合唱漏词 |
| 逐字对齐 | [Qwen3-ForcedAligner-0.6B](https://huggingface.co/Qwen/Qwen3-ForcedAligner-0.6B) | 已知歌词直接产出词 / 字级时间，含中日英等 11 种语言 | 官方单段上限为 5 分钟，需要长曲切段与绝对时间偏移；对齐模型说明以语音为主，唱歌长音仍需标注集验证。模型卡标记 Apache-2.0 |
| Whisper 加速 | [faster-whisper](https://github.com/SYSTRAN/faster-whisper) | CTranslate2 后端支持 CPU / GPU INT8，保留 Whisper 多语能力 | MIT；模型需转换为 CTranslate2 格式。CUDA / cuDNN 要按引擎版本配套，不能仅因为 PyTorch 可用就认定此后端可用。现有 stable-ts 依赖带有相关适配代码，仍需验证与当前词时间及局部对齐接口的组合 |
| 苹果与端侧 | [whisper.cpp](https://github.com/ggml-org/whisper.cpp) | C/C++、量化、Metal、Core ML，官方列出 Windows / Linux / Mac / Android / iOS | MIT；模型格式和调用边界不同，现有 Python 对齐逻辑不能原样照搬。Core ML 首次编译开销与热启动分开测，不能把编码器加速比当整首歌加速比 |
| 高质量人声分离 | [Mel-Band RoFormer 论文](https://arxiv.org/abs/2310.01809)、[KimberleyJSN 权重卡](https://huggingface.co/KimberleyJSN/melbandroformer) | 论文在 MUSDB18HQ 的人声、鼓及其他声部任务上报告优于 BS-RoFormer；可作为当前 MDX 的质量档候选 | 论文的架构结果不能直接代表任意社区 checkpoint。该特定权重卡标记 MIT，但正文信息少，应锁定权重、配置、作者来源并保留声明；显存和单曲耗时需实际测量 |
| 多乐器分轨 | [Demucs v4](https://github.com/facebookresearch/demucs) | `htdemucs` 提供 vocals / drums / bass / other，可作多轨研究比较 | 代码为 MIT，但作者[明确说明预训练权重仅供科学用途](https://github.com/facebookresearch/demucs/issues/327#issuecomment-1134828611)，不作为通用产品模型直接分发。原仓库已归档；`htdemucs_ft` 上游描述约需 4 倍时间，六轨模型的钢琴效果存在已知局限 |
| 轻量中日韩识别 | [SenseVoiceSmall 模型卡](https://huggingface.co/FunAudioLLM/SenseVoiceSmall)、[官方实现](https://github.com/QwenAudio/SenseVoice) | 非自回归，支持普通话、粤语、英日韩识别；适合作为速度侧候选 | 语音基准不等于唱歌表现；时间戳与长音仍需专门验证。当前模型卡为自定义 `model-license`，不能从实现仓库的代码许可推断权重许可；集成及再分发前需审核其模型条款 |
| 英文专项 | [Distil-Whisper large-v3](https://huggingface.co/distil-whisper/distil-large-v3) | 官方定位为英文 Whisper Large v3 蒸馏替代，强调速度 | MIT；这是英文系列，不能作为默认中文、日语歌词模型的等价替代。仅进入英文专项评测 |
| 旋律 / MIDI | [Spotify Basic Pitch](https://github.com/spotify/basic-pitch) | 轻量多音符转录和弯音，适合将单独声部导为 MIDI | Apache-2.0；上游建议一次处理单个乐器，完整混音应先分轨。输出音符不等同于歌曲和弦或最终练唱评分 |
| 音高轨迹 / 练唱 | [torchcrepe](https://github.com/maxrmorrison/torchcrepe) | CREPE tiny / full、周期性置信度、Viterbi 解码，可构建参考旋律与用户音高对照 | MIT；需处理静音与八度错误、节奏容错及麦克风延迟。官方说明静音也可能出现高置信度结果，不能直接将基频误差映射为评分 |

### 逐字时间的接入边界（2026-09-23）

[Qwen3-ASR 官方仓库](https://github.com/QwenLM/Qwen3-ASR/)提供 `Qwen3ForcedAligner.align(audio, text, language)`，返回字词起止；[模型卡](https://huggingface.co/Qwen/Qwen3-ForcedAligner-0.6B)列出中文、日语等 11 种语言及最长 5 分钟输入。官方表格把 **ASR** 的音频类型列为歌声、带伴奏歌曲，而 **ForcedAligner** 列为语音；因此不能把 ASR 的歌声识别成绩直接解释为已知歌词在唱歌中的逐字对齐成绩。ASR 的 `return_time_stamps=True` 也需要额外加载 ForcedAligner，不是单靠 ASR 模型即可获得字界。

当前官方 `qwen-asr==0.0.6` [依赖清单](https://github.com/QwenLM/Qwen3-ASR/blob/main/pyproject.toml)需要额外的 `nagisa`、`soynlp`、`accelerate` 等包。现有运行环境未安装 `qwen-asr`，处理主机也未缓存该模型；官方按模型名加载会自动下载权重。为保留用户主动准备模型的流程，本次不在后台安装依赖或下载大权重，也不把未经过真实歌声评测的模型设为默认。后续接入应先固定权重版本、大小和 SHA-256，纳入现有下载与离线包，再测中文、日语、长音、间奏和合唱的人工字边界误差。

现行默认由已安装的 [stable-ts](https://github.com/jianfch/stable-ts) 与工程选定的 Whisper 权重尝试声学字词时间。中文多字片段会在有界短句内按单字再次声学对齐；仅当文本完整匹配、每字有正时长且时间位于句内时保存。重试受每句 12 秒 / 48 字及整批 64 句 / 360 秒素材预算限制，足以覆盖常见长度的整首歌曲；超出预算或对齐未通过的行保留行级时间并标记“逐字待校”。这些门槛是本工程的保守实现规则，不是上游模型的歌声准确率声明。

## 有条件的性能参考

[faster-whisper 官方基准](https://github.com/SYSTRAN/faster-whisper#benchmark) 在 RTX 3070 Ti 8 GB、CUDA 12.4、Large-v2、beam size 5、13 分钟音频条件下，列出 OpenAI Whisper FP16 为 143 秒 / 4708 MB，faster-whisper FP16 为 63 秒 / 4525 MB、INT8 为 59 秒 / 2926 MB。这支持将其列入速度评测，但与本项目的 Turbo、stable-ts、GPU 环境及歌声素材并非同一配置。

[Qwen3-ASR 官方说明](https://github.com/QwenLM/Qwen3-ASR) 将 0.6B 定位于效率折中、1.7B 定位于更强识别。128 并发下的吞吐宣传不适合作为个人单任务性能承诺。权重可从 Hugging Face 或官方列出的 ModelScope 获取，有利于为不同网络环境建立可核验的镜像策略。

[SenseVoice 官方性能说明](https://github.com/QwenAudio/SenseVoice#computational-efficiency) 报告其测试配置下快于 Whisper；需把编码器时长、VAD、标点及时间戳后处理合并后，才与完整 KTV 流程比较。

当前增强分离档仅改变重叠和去噪参数，不能标为“新模型”。男女声 checkpoint 解决的是声学源分离，ASR 的说话人分段标签也不等同于可播放的男声 / 女声音轨。

## 进入产品前的最小评测

使用有权处理的固定素材清单，记录原文件 SHA-256、采样率、切片区间、参考歌词、人工字边界和分轨真值（如果有）。至少包含中文、日语、英语，以及清唱、伴奏、长音、快速咬字、间奏、合唱和明显噪声。合成素材可测工程稳定性，不能替代真实唱歌质量集。

| 任务 | 指标 | 评测注意点 |
| --- | --- | --- |
| 分离 | 有真值时 SDR / SI-SDR；无真值时盲听残留人声、串音、瞬态和乐器损伤 | 同一采样率、时长、精度和重叠设置；分别报告基础人声、男女声和多乐器任务 |
| 歌词识别 | 中文 / 日语 CER，英文 WER；漏句、重复句、间奏幻觉率 | 文本规范化规则固定，单独报告原混音与分离后的人声输入 |
| 字词对齐 | 人工边界的绝对误差中位数 / P95，长音覆盖、跨段偏移、人工修订量 | 不把平均分配整句时间视为模型逐字结果；保留不可靠结果的人工审核入口 |
| 性能 | 冷启动、热启动、纯推理时间、端到端时间、峰值显存 / 内存、磁盘体积 | 每项至少 3 次，固定设备及线程数；实际后端写入回执，GPU 错误不静默切换 CPU |
| 安装 | 干净环境下载、断网缓存复用、模型包校验、依赖冲突、平台启动 | Windows NVIDIA、Linux NVIDIA、Apple Silicon 分别记录，不能由一个平台推断其他平台通过 |

建议一次只增加一个候选的可选后端及完整回执，取得固定样本结果后再决定默认值。模型清单与下载功能现在已独立于 AI 环境；新增候选时需要同步模型配置、摘要、来源与对应许可证，并检查推理加载路径确实消费同一份缓存。

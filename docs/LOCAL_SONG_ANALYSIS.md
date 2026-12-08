# 本地歌曲分析与复核

工作室以原音频起点为统一时间基准，保存唱声身份候选、节拍、和弦、局部调性及模型证据，供试听复核和 DAW 对照。先准备原调、原速、完整时长的人声音轨与准确歌词时间，再运行身份匹配和结构化和声分析。

## 模型准备与验收

设置页“本地模型”分别展示文件下载/校验、Web 推理接入、环境准备与质量验收。和声模型复用独立环境；Sony 唱声身份模型可通过模型下载清单准备。环境准备检查只确认文件及依赖存在；实际推理、目标歌曲识别质量和严格断网运行需要分别验证。

身份 Worker 需要 `numpy`、`soundfile`、`torch` 与 `torchaudio`。完整 AI 环境提供这些依赖；核心运行包需先安装 AI 组件或通过 `BILIKTV_SINGER_IDENTITY_PYTHON` 指定已准备的环境。

Sony BYOL 使用官方 44.1 kHz TorchScript 权重，缓存项为 `singer-identity/byol/model.ts`。源码运行时通常位于 `.models/singer-identity/byol/model.ts`；便携环境由共享模型缓存解析路径。可设置 `BILIKTV_SINGER_IDENTITY_ROOT` 指向包含 `model.ts` 或 `byol/model.ts` 的目录，`BILIKTV_SINGER_IDENTITY_PYTHON` 指定独立解释器。源码根目录可主动准备权重：

```powershell
.\.venv\Scripts\python.exe -m biliktv.model_downloads download sony-singer-identity
```

代码及权重库分别有 [Sony 仓库 MIT 许可](https://github.com/SonyCSLParis/ssl-singer-identity)和[权重库 MIT 标注](https://huggingface.co/BernardoTorres/singer-identity)。参考音频的使用许可单独记录。结构化和声环境准备见[模型安装](HARMONY_MODEL_INSTALL.md)与[结构化和声](STRUCTURED_HARMONY.md)；ChordMini、ChordFormer、CREMA 的代码、权重与预期用途仍需逐项审查。

严格断网验收应在权重和依赖准备完成后，关闭主机外网，使用本地素材实际运行身份匹配、和声分析与导出，并保留任务及模型记录。文件下载成功、本地推理接口或一次联网试运行都不能代替该验收。模型清单中未知费用、审批和离线状态保留为空；本地执行与云端服务分别记录。

## 多参考身份匹配

1. 在资源库打开工程，确认已有完整人声音轨，校正歌词行的起止时间。
2. 在工程 JSON 所在目录建立 `singer-references/library.json`，复制[参考库示例](examples/singer-library.json)，并将参考音频放入示例的 `audio/` 子目录。
3. 替换身份标签、音频路径、独唱时间范围、素材来源和许可。相对音频路径从 `library.json` 所在目录解析；Web 模式下，清单与参考音频都须位于工程目录内。
4. 在歌词编辑器“高级角色分析 → 识别方式”选择“本地多参考身份匹配”，点击“匹配参考身份”。任务完成后重新加载，查看“参考身份候选与待复核时段”。

每个身份至少需要两条不同的、人工确认的独唱参考片段，显式填写 `confirmed: true`、`overlap: false`。参考可以来自不同文件，或同一文件的不同时间范围；复制同一参考不会增加证据。过短、静音或无法获得有效特征的片段会被排除。

示例 `threshold: 0.80`、`margin: 0.08` 是未校准的格式示例。应使用独立已知身份、相似声线及未知演唱者样本设定阈值与第一/第二候选差距，保留校准记录。`min_seconds`、`window_seconds`、`min_rms` 控制有效片段、分析窗口和低音量过滤。余弦相似度不是正确概率；`known_identity` 仍是等待复核的身份候选。只有一个可用身份时不存在第二候选，`margin` 不参与判定。

`singer_id` 表示参考库中的唱声身份；`character_id`、`voicebank_id` 是用户提供的映射。模型并未因此证明角色或声库来源，跨歌曲、不同唱法、VOCALOID 及相似声线需要独立质量验收。

结果单独写入工程的 `singer_identity`，包含候选、未知身份、证据不足、待处理重叠及输入哈希。原有歌词角色、`singer_id`、显示名和手动标注保存在各自字段；自动身份候选与这些标签可以一起复核。歌词时段、重叠标记或人声音轨改变后应重新匹配。

当前重叠判断来自既有 `duet` / `overlap_state` 标记与歌词时间区间交叠，不是声学人数检测。它保留待处理区间；该身份流程不生成多唱者独立音轨。完整多唱者分轨与跨作品角色准确率仍需专项评测。

独立调用可使用以下 CLI，将示例路径换成实际文件：

```powershell
.\.venv\Scripts\python.exe -m biliktv.singer_identity "D:\Songs\Example\project.json" "D:\Songs\Example\vocals.wav" "D:\Songs\Example\singer-references\library.json" --output "D:\Songs\Example\singer-identity.json"
```

该命令输出身份分析 JSON；Web 任务负责把结果绑定到工程修订和人声音轨。输出路径不得覆盖输入工程、模型或参考素材。参考库 `settings.encoder` 可选 `sony-byol`（默认）或 `3dspeaker-fusion`；同性别盲聚类与双声纹模型融合设计及实测见[同性别音色区分与评估](TIMBRE_DIARIZATION.md)。

## 和声、节拍与证据

在“和声练习”选择“结构化和声 · 旋律与节拍”。原曲提供 Beat This! 节拍概率，独立人声提供 CREPE 单音音高，伴奏提供 ChordFormer 和弦证据；局部调性与按拍解码保留候选供复核。缺少独立人声时，旋律来源标为不可用。

JSON 保留 `raw_beats`、解码后的 `beats`、`raw_chords`、`decoded_chords`、`pitch_trace` 和 `evidence`。原始和弦及音高记录可能按上限抽样，采样步长由 evidence 中的 hop/stride 字段说明。evidence 还记录实际设备、组件版本、权重哈希与分数类型。调性分数、和弦分数和音高周期性均未校准为正确概率；人工校正后的当前和弦与原始模型证据分别保存。

已知变拍时，点击“添加拍号段”，填写各段首拍秒数与 2/4–12/4 拍号，重新分析。首拍吸附到检测拍点，人工拍号按段约束小节分组；它不能修复错误拍点。未设置拍号时显示重拍候选间隔，不能由候选间隔直接确定拍号。当前拍号分母固定为 4，弱起的记谱归属仍需人工确认。

## 原始时间轴导出

保存当前校正后，在和声页点击“导出歌曲分析包”，得到 `song-analysis.zip`：

| 文件 | 内容 |
| --- | --- |
| `analysis.json` | 原音频起点的秒数、`[start,end)` 区间、身份事件、原有歌词身份标注、节拍、局部调性、模型证据、输入哈希及各模型和声结果 |
| 各类 `*.csv` | 身份事件与标注、节拍、速度、拍号、小节、当前/原始/解码和弦、局部调性、转调候选及音高记录 |
| `tempo-meter.mid` | 有足够拍点时生成的速度/拍号元事件轨；拍号只来自人工设置 |
| `README.md` | 本次事件数量、时间基准和复核说明 |

速度轨从相邻检测拍点的秒数间距计算，按段保持恒定速度，首尾延续最近速度。未设置人工拍号的区域把检测拍点解释为四分音符，并在 `beat_unit_source` 标为 `assumed`；这项假设须按原曲复核。小节编号表示分析区间，不自动认定弱起属于完整第一小节。局部调性变化作为转调候选输出；节奏型变化分类当前未计算。

“导出歌曲和弦 MIDI”是按真实秒数放置的和弦音符轨，与分析包的速度/拍号轨用途不同。功能谱 SVG 使用界面填写的 BPM、每小节拍数和起点，应按原曲手动核对。工程修订、参与分析的媒体或身份时间绑定改变后，先重新加载并分析，再导出。

## 标注对照

从和声页“导出分析 JSON”取得单份模型结果；准备连续、与原曲秒数对齐的 LAB 参考，在已安装 `mir_eval` 的模型环境运行：

```powershell
.\.models\harmony\chordformer\.venv\Scripts\python.exe scripts\evaluate_harmony.py references\song.lab exports\song-harmony.json --output exports\harmony-evaluation.json
```

评测报告给出根音、三和弦、转位、四和弦及过/欠切分指标。该 CLI 接受单份和声 JSON 或含 `analyses` 的接口快照；分析包的规范化 `analysis.json` 使用另一种结构。身份质量另需包含已知/未知身份、相似声线、重叠与跨曲样本的人工对照；文件数量、候选数量或能运行均不构成质量验收。

[MedleyVox 复现权重](https://huggingface.co/Cyru5/MedleyVox)的 CC BY 4.0 标注用于安排许可审查基线；[Beat This!](https://github.com/CPJKU/beat_this#license)明确代码及发布权重 MIT。许可依据、部署接入与歌曲效果分别记录，研究候选见[声线模型研究](VOICE_MODEL_RESEARCH.md)。

# 旋律、节拍与功能约束的和声分析

## 工程入口

在“和声练习 → 和弦模型”选择 **结构化和声 · 旋律与节拍**，点击分析。该模式独立保存为 `structured`，可与 BTC、ChordNet、ChordFormer、CREMA 及本地频谱结果对照。

建议使用已经分离伴奏和人声的工程。伴奏用于和弦证据，归档原曲用于节拍，人声用于单音旋律。缺少人声时会明确提示，仅用伴奏估计调性。三个音轨必须保持原始时间与音高；任何参与分析的音轨改变都会使这份结果失效。

时间轴展示小节区间；片段详情显示拍号或重拍候选间隔、BPM、局部调性和半拍起音强弱。罗马数字随局部调性变化；人工校正整体参考调性后，以人工值为准。JSON 保存拍点、小节、节奏强弱、局部调性和分段拍号。现有 MIDI 仍按真实秒数导出，固定 BPM 的功能谱导出仍需用户填写参数。

### 分段拍号校正

在结构化模型下点击“添加拍号段”，填写该乐段首拍时间和拍号，再重新分析。当前支持 2/4–12/4；首拍时间吸附到最近检测拍点，每段持续到下一变化点或歌曲结束。设置参与小节网格、局部调性和和声解码，并随分析结果保存；失败重试保留设置。末尾或变拍前不足一小节的区间单独标记。

没有提供拍号的区间显示“重拍候选 · N 拍”。相邻检测重拍之间的拍数不能直接证明真实拍号，漏检与多检可能造成长短不一的候选间隔。

## 实现流程

1. **节拍与重拍**：原曲进入 Beat This! `final0`，逐帧拍点概率交给 madmom 独立 Beat DBN 联合解码速度与拍点。默认范围 55–215 BPM，允许速度变化；0.5 阈值裁剪首尾弱证据区间。原始峰值另存 `raw_beats`，解码网格保存为 `beats`。有分段拍号时，从各段首拍按指定拍数建立小节；该段内检测重拍的漏检、多检不会改变拍号。没有分段拍号时，相邻重拍构成候选区间。中间的弱证据或休止仍可能被补拍，须试听校正。
2. **旋律证据**：独立人声进入 CREPE full，20 ms 步长。过滤低音量与低周期性帧，保留有依据的旋律音级。此处是单音人声音高估计，合唱及器乐主旋律仍有局限。
3. **和弦声学证据**：复用 ChordFormer 五折模型的结构概率与上游和弦词表，保留候选概率而非只使用最终标签。现有模型权重未重新训练。
4. **局部调性**：以小节为单位，在前后三小节范围融合旋律与伴奏。24 个大小调候选同时考虑音级轮廓、和弦性质相容性及属到主的解决；序列解码抑制频繁跳调。短暂离调不必触发转调。
5. **和声进行**：每拍聚合声学证据，以小节首拍为优先换和弦位置，其余拍允许有依据的变化。软调性惩罚和属解决加分参与 Viterbi 解码；最后合并相同相邻和弦。自动边界位于拍点，人工校正仍可自由调整。
6. **节奏型展示**：按每拍前后半拍统计起音强度，显示各小节的强弱序列。该表示描述起音密度与重音，尚不是鼓型分类或多声部节奏转谱。

当前功能先验包含调内和弦性质、自然/和声小调和属解决，也允许调外和弦；尚未实现完整的乐句终止式分类、调性层级或经过音/延留音的声部分析。旋律单独不足以可靠区分关系大小调，因此保留和声证据参与判断。

### 当前解码参数

参数位于 `biliktv/harmony_structure.py`，作为初始工程先验，未通过独立标注集拟合：

| 参数 | 当前值 |
| --- | --- |
| 有效旋律与伴奏音级权重 | 0.7 / 0.3 |
| 局部调性上下文 | 当前及前后三个小节 |
| 调性改变代价 | 4；关系大小调之间为 2 |
| 和弦改变代价 | 小节开始 1.2；其余拍 2.8 |
| 调外音惩罚 | 0.7 × 调性匹配值 × 调外音比例 |
| 属向下五度解决加分 | 0.25 |

匹配值表示本解码器的相对证据，未校准为正确概率。后续应在独立歌曲上同时评价和弦标签、边界和局部调性；不能以“分段变少”作为质量通过标准。

## 成熟方案调研与选择

| 方案 | 已有能力 | 工程选择 |
| --- | --- | --- |
| [Beat This!](https://github.com/CPJKU/beat_this)（ISMIR 2024） | 已发布模型的节拍、重拍检测；可直接运行，无需 DBN 后处理 | 已接入官方 `final0`，用于提供音乐时间网格 |
| [CREPE / torchcrepe](https://github.com/maxrmorrison/torchcrepe) | 有公开权重的单音音高估计；提供周期性与静音过滤 | 已接入 full，用于独立人声；不能直接把混音当作单音旋律输入 |
| [Sheet Sage](https://github.com/chrisdonahue/sheetsage) | 从音频生成含旋律、和弦的 lead sheet，具有完整的研究系统与权重 | 最接近整套需求的现成路线；依赖较多且较脆弱，官方建议 Docker。转录模型为 CC BY-NC-SA 3.0；本次未直接引入整套运行栈 |
| [联合调性、和弦、低音推断](https://arxiv.org/abs/1107.4969) | 已有将调性、和弦与低音联合建模的研究依据 | 本工程采用声学证据加时序约束这一方向，当前自定义解码器不等同于论文完整系统或其训练权重 |
| [显式时长 HMM](https://ismir2012.ismir.net/event/papers/445_ISMIR_2012.pdf) | 使用和弦时长分布约束切换，处理过分割 | 当前以拍点及分层切换代价实现较小的可运行版本；学习时长分布需要可靠的对齐训练标注 |

Sheet Sage 的论文重点是旋律转录；其官方 README 也说明没有为所发布 HookTheory 数据给出官方和弦识别评测建议。现成组件足以建设可运行流程，但尚不能据此宣称复杂流行/摇滚歌曲的和声与转调已经解决。

## 本机模型准备

复用 `.models/harmony/chordformer/.venv`，本机为 Python 3.11.15、PyTorch 2.9.1+cu128、NumPy 1.24.3、librosa 0.9.2。ChordFormer 仍要求 CUDA，GPU 错误直接报告。

新增包：`beat-this==1.1.0`、`torchcrepe==0.0.24`、`torchaudio==2.9.1`、`einops==0.8.2`、`rotary-embedding-torch==0.9.1`、`soxr==1.1.0`。本机 torchaudio 版本显示 `2.9.1+cpu`；实际推理使用 PyTorch CUDA 张量，已完成 RTX 5070 Laptop GPU 实测。

| 资源 | 大小 / SHA-256 |
| --- | --- |
| [Beat This! final0](https://cloud.cp.jku.at/public.php/dav/files/7ik4RrBKTS273gp/final0.ckpt) → `chordformer/structure/final0.ckpt` | 81,058,141 bytes；`8c328b45f59d8dd3dff219253ff6a8d6482be57d0133a29140e2febbf8eb8331` |
| torchcrepe 0.0.24 包内 `assets/full.pth` | 88,991,291 bytes；`133225604dedd2e4005f8bbd1bd0a2ec073ba8b7a6cd31ff6d5edbbfa3539986` |

`structure/ready.json` 记录本机安装及 GPU 加载检查，`structure/beat-dbn.json` 记录节拍解码器烟测。界面就绪检查要求既有 ChordFormer 文件、解释器、节拍权重及这两份记录。实际 worker 只使用本地文件，未准备时不会在分析过程中自动下载。环境更换后需要重新检查；安装命令见[模型环境文档](HARMONY_MODEL_INSTALL.md#结构化节拍解码器2026-09-29)。

### 后处理与符号推理方案

- [madmom Beat DBN](https://madmom.readthedocs.io/en/v0.16/modules/features/beats.html#madmom.features.beats.DBNBeatTrackingProcessor)：已接入原曲节拍概率，CPU 执行传统时序解码，Beat This!/CREPE/ChordFormer 神经推理继续使用 GPU。该解码器不指定每小节拍数。上游 DownBeat DBN 为候选拍号分别解码并选择整曲最佳结果，因此 `[3, 5]` 参数不能直接表达段内 5/4→3/4 的拍号变化。
- [和弦时长与和声语言模型](https://arxiv.org/abs/1808.05335)：可进一步独立约束和弦持续拍数，论文实验词表为大、小三和弦及 N。当前仍采用按拍 Viterbi；增加先验前需同时核对前奏短和弦与主歌持续和弦。
- [AugmentedNet](https://github.com/napulen/AugmentedNet)、[AnalysisGNN](https://github.com/manoskary/analysisgnn)：可分析调性、功能等符号结构，但需要完整量化乐谱。当前单音人声音高不足以构成等价输入，待有可信 MusicXML 或复调转录时单独评估。

### 局部参考评估

`scripts/evaluate_harmony.py` 使用模型环境已安装的 mir_eval，接受连续、已对齐的 LAB 参考与分析 JSON，报告根音、三和弦、低音、四和弦和过/欠切分指标。支持单份导出及含 `analyses` 的接口快照，按参考的起止范围裁剪评分，空洞按 N 计入。运行示例：

```powershell
.models/harmony/chordformer/.venv/Scripts/python.exe scripts/evaluate_harmony.py reference.lab saved-analysis.json --output scores.json
```

用户提供的简化谱已独立转录为 44 小节、47 个和弦事件；前奏前三小节均为 2+3 拍两个和弦。当前局部时间依靠检测拍点辅助对齐，只用于诊断，不作为人工逐秒真值或全曲准确率。尤其 Csus4/F 与 Fsus2 的音级及低音可能相同，根音拼写差异需和声语境判断。前奏完整标签仍是主要待改进区域。

## 验证与剩余限制

2026-09-29 运行算法、模型适配器、HTTP 保存/切换/工程 ZIP 和音源指纹回归，结果为 **75 passed、3 skipped**。新增的节拍解码和评估测试需要模型环境，在该环境分别执行，均通过；节拍测试覆盖假峰、弱拍恢复和从 100 到 150 BPM 的渐变。前一日的前端和声测试 **20 passed**、生产构建通过；本轮未修改前端源码。原有检查覆盖帧级闪烁抑制、强证据调外和弦保留、5/4→3/4 分段及错误重拍干扰、拍号参数重试与保存、局部转调、属解决消歧，以及更换人声音轨仅使相关分析失效。

2026-09-29 从实际前端发起《Imprisoned XII》分析，任务成功完成。保存 2.96 秒起 5/4、14.34 秒起 3/4，得到 **111 个和弦片段、105 个小节或边缘区间、可靠人声音高覆盖约 54.8%**。前奏四小节边界为 2.96、5.82、8.64、11.50、14.34 秒，每小节五拍；后续区间采用 3/4。API 验证全部自动和弦边界位于拍点，原五个模型的分析内容保持相同，试听音轨范围请求返回 HTTP 206。拍号来自人工谱面约束，本次验证证明设置进入了完整分析与保存流程。

同一份拍点概率中，原始峰值为 331 拍，Beat DBN 输出 318 拍，另保存歌曲首尾两条边界；相邻拍间隔从 0.10–1.32 秒收敛至 0.54–0.60 秒，小于 250 ms 的间隔从 14 个降为 0。小节区间数由旧解码的 109 降为 105。2.96–79.28 秒的临时谱面对照中，三和弦评分保持相同；部分边界移动 20 ms。前奏三和弦评分仍仅约 0.305，因此节拍稳定性改进不能作为复杂和弦识别通过标准。此对照依赖检测拍点辅助对齐，只作局部回归。

可复现的针对性检查：

```powershell
.venv/Scripts/python.exe -m pytest tests/test_harmony_structure.py tests/test_harmony_models.py tests/test_harmony_server.py tests/test_harmony.py tests/test_harmony_evaluation.py tests/test_harmony_beats.py -q
.models/harmony/chordformer/.venv/Scripts/python.exe -m unittest discover -s tests -p test_harmony_beats.py -q
.models/harmony/chordformer/.venv/Scripts/python.exe -m unittest discover -s tests -p test_harmony_evaluation.py -q
```

前端改动时，在 `web` 目录运行 `npm test -- src/harmony.test.ts` 与 `npm run build`。本机真实任务的校验快照位于 `.local/structure-validation/dbn-result.json`，检查与局部对照分别为 `dbn-validation.json`、`dbn-evaluation.json`，不作为仓库发布内容。

已观察到的误差：自动重拍存在错位，分段拍号校正可固定小节拍数，但检测拍点漏检、多检仍会影响小节相位；自动变拍识别尚未验收。A 小调与 C 大调的局部中心仍会混淆；密集合唱可能影响旋律音高。提供的简谱只有一页、并非完整音频的逐秒金标准，不能直接报告整曲 WCSR。应先完成参考谱与录音的拍点/小节对齐，再以 [mir_eval](https://mir-eval.readthedocs.io/latest/api/chord.html) 同时计算标签与过/欠分割指标，并单独核验变拍和转调。

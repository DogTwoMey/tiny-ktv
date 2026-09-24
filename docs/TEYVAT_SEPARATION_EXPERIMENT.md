# 《提瓦特民谣》七角色音轨实验

更新：2026-09-24。验收目标是生成可单独试听、角色正确的七条音轨。目前已完成公开本地模型的分离、参数比较和歌曲内微调；**尚未证明能正确恢复七种同时重叠的歌声**。

## 素材与角色依据

原曲为本地 `【原神生日会】提瓦特民谣_project_e8bcacd3` 工程，时长约 220.65 秒。六位歌手演唱七种角色声线：荧、茜特菈莉、丝柯克、嘉明、胡桃、凯亚、蒂莱尔，其中丝柯克和嘉明均由谢莹演唱。角色名单依据[原作者作品页](https://www.bilibili.com/video/BV1NRnSzHEdu/)，领唱段落由原 MV 画面和本地歌词时间线复核。[参考标注与逐帧证据](D:/bili-ktv/.work/teyvat-voices/reference.json)。

用户提供的百度百科页面未成功读取，因此没有将其正文视作已核验资料。MV 画面可以支持领唱角色归属，不能证明片段没有和声，也不能证明最终合唱中每一个角色均有独立可恢复的声部。

原始工程保持原样。实验使用既有人声轨，其 SHA-256 为 `d7c0a579fa9a8240cde64d86c08fce211ea8cd451f4ab05bfe2215fccc186636`。人声轨本身可能含混响、伴唱和伴奏残留，这限制了后续参考注册与微调的数据纯度。

## 评测方法

从七段已核对领唱角色的区间各截取两秒，统一到 24 kHz、单声道、每源 RMS 0.04，构造四组双声部混合及一组七声部混合。被叠加的参考波形均已保存，因此可以量化其重建误差；这些参考来自歌曲人声轨，不能等同于录音室提供的纯净单角色声部。[构造脚本](D:/bili-ktv/.work/teyvat-voices/make_separation_benchmark.py)、[完整素材清单](D:/bili-ktv/.work/teyvat-voices/separation-benchmark/manifest.json)。

共享模型比较在 16 kHz 进行，指标为 SI-SDR 相对原混合的改善；正值表示该指标改善，负值表示退步。匿名输出使用最佳排列计分，这只是评价时对齐身份，不会改善音频。七声部递归实验从八条叶音轨中选择最佳七条，属于有真值辅助的乐观评估。

共享 SI-SDR 函数已修正静音边界处理，并对当时保存的 1131 个 WAV、5838 项分数进行复核。一个非目标角色比较触及 -120 dB 下限，其余分数最大变化约 1.13×10⁻¹⁰ dB；五组递归实验的最佳匹配均未改变，主要结论保持不变。[指标审计收据](D:/bili-ktv/.work/teyvat-voices/metric-audit/receipt.json)。

这些人工混合用于检验波形恢复能力；其节奏、音高相关性和声部平衡与原曲合唱不同。原曲 24–30、111–119、174–190 秒也已实际推理并保存试听文件，但没有独立录音真值，不能给出同样含义的 SI-SDR 分数。机器评分不代表已通过人工试听验收。

## 公开模型的实测

以下为四组双声部混合的平均 SI-SDR 改善，单位 dB。模型版本、权重校验、许可与公开来源见[模型调研](VOICE_MODEL_RESEARCH.md)。

| 模型 | 茜特菈莉／丝柯克 | 丝柯克／嘉明 | 荧／胡桃 | 凯亚／蒂莱尔 | 四组平均 |
| --- | ---: | ---: | ---: | ---: | ---: |
| UNMIXX 原始权重 | -1.62 | +7.93 | +2.58 | +15.09 | +6.00 |
| MedleyVox 社区 iSRNet 权重 | +1.59 | +2.18 | +2.53 | +12.54 | +4.71 |
| MossFormer2 SS 16K | -1.07 | +1.61 | +0.16 | +13.98 | +3.67 |

UNMIXX 的双声部平均较高，MedleyVox 在四组上均有正向改善，并在相近的茜特菈莉／丝柯克组更好。PS4 参考说话人提取已跑通七个注册角色，但四组双声部和七声部测试大多退步，不能作为本曲最佳方案。

UNMIXX 已比较直接输入、零填充、反射、循环上下文及输入增益，共 36 个条件。不同组合需要不同条件，没有得到一个稳定覆盖全部角色的统一改进。修正了上游最后一次波形一致性处理中丢失源轴的形状问题，保留原权重；单项 SI-SDR 变化很小，修正主要让批量和多输出实验的张量语义成立。[参数实验与差异](D:/bili-ktv/.work/teyvat-voices/unmixx/REPORT.md)。

七声部混合的早期直接输入基线上，UNMIXX 三层递归平均 SI-SDR 约 -7.32 dB，改善约 +0.48 dB；MedleyVox 直接递归约 -7.17 dB，改善约 +0.63 dB。后续两曲统一上下文验证中，UNMIXX ensemble 将七声部平均 SI-SDR 提高到 -6.55 dB、改善 +1.25 dB；这些数据参与了参数选择。完整参数结果见[两曲上下文比较](BUHU_SEPARATION_EXPERIMENT.md)。即使评价时使用最优身份匹配，仍有明显源混叠。生成七个文件或让输出求和接近输入，都不足以认定角色分离正确。

完整逐角色指标、上下文参数和各次检查点保留在[汇总](D:/bili-ktv/.work/teyvat-voices/separation-summary.json)，原始 WAV 分别在 `unmixx/outputs`、`medleyvox/outputs`、`mossformer/outputs`、`ps4/outputs` 实验目录。

补充运行的官方 SepFormer Libri3Mix 是 8 kHz 三源语音模型。在同一首轮四组双声部基准上，平均改善 +2.36 dB，3/4 组正向；七声部递归九叶的平均 SI-SDR 为 -8.05 dB，改善 -0.26 dB。双声部从三路、七声部从九路中按真值最佳匹配，因此与两源模型的输出数量条件不同。两曲 75 条原幅值浮点输出中，74 条峰值超过 1，最高约 113.03，直接播放可能削波；SI-SDR 不计统一增益误差，原始输出的求和残差另有记录。该轮没有运行原曲合唱。[SepFormer 实验与文件校验](D:/bili-ktv/.work/teyvat-voices/sepformer/README.md)。

WeSep 官方 ECAPA-BSRNN 也已实际运行，属于与 PS4 同架构、不同权重的固定参考目标提取。为核对官方 CLI 与训练数据的参考特征差异，预先比较了两套前处理；按两曲验证双声部平均改善的等权均值，冻结选择 `training_feature`（波形乘 32768、Hamming、推理 dither=0）。该条件在本曲首轮四组双声部上平均改善 +3.418 dB，七声部改善 +0.054 dB；目标身份固定，不使用真值重排。这不是本曲后续 21 组跨句最终测试的结果，也未证明七条目标音轨干净。[WeSep 来源与结果](D:/bili-ktv/.work/multisong-voices/wesep/README.md)、[官方前处理审查](D:/bili-ktv/.work/multisong-voices/wesep-audit-review/README.md)。

## 预训练模型的跨句最终测试

参数冻结后，UNMIXX 和 MedleyVox 使用七段各 1.5 秒的独立时间片段，覆盖全部 21 个双声部组合及七声部混合。共享评分为 16 kHz，匿名输出按真值最佳匹配；这是原始预训练权重的推理参数测试，与下一节七固定角色头的微调实验分别计分。[最终片段清单](D:/bili-ktv/.work/teyvat-voices/unmixx-finetune/test-benchmark/manifest.json)。

| 模型与参数 | 双声部平均改善 | 正向组数 | 最低组改善 | 七声部平均 SI-SDR | 七声部改善 |
| --- | ---: | ---: | ---: | ---: | ---: |
| UNMIXX direct | +6.785 | 18/21 | -1.014 | -7.576 | +0.357 |
| UNMIXX ensemble | +7.883 | 21/21 | +0.013 | -6.883 | +1.050 |
| MedleyVox direct | +0.768 | 10/21 | -4.034 | -7.612 | +0.322 |
| MedleyVox ensemble | +1.374 | 14/21 | -3.665 | -7.696 | +0.238 |

表中单位为 dB，正向组数按一组两个源的平均值判断。UNMIXX ensemble 的 42 个单源中仍有两个退步：荧／茜特菈莉组中的荧为 -1.538 dB，荧／蒂莱尔组中的荧为 -0.218 dB。因此 21/21 组正向不能解释为全部声音恢复正确。七声部平均 SI-SDR 仍为负，也没有原曲合唱的干净七轨验收结果。[UNMIXX 最终收据](D:/bili-ktv/.work/multisong-voices/final-results/unmixx/receipt.json)、[MedleyVox 最终收据](D:/bili-ktv/.work/multisong-voices/final-results/medley/receipt.json)。

两曲最终结果的 504 个 WAV（含 152 个混合输入副本）已独立检查时长、有限值、非静音与文件哈希；352 条模型输出的最佳匹配复算不变，340 个被匹配源分数与收据的最大差异约 6.31×10⁻⁸ dB。文件与评分检查不替代分离质量验收。

## 歌曲内微调与独立复核

双源 UNMIXX 使用互斥时间段做 200 步微调，验证集平均最佳检查点仍为初始权重。七角色版本保留预训练骨干，将输出掩码改为七个固定角色头，进行 600 步、学习率 0.0003 的小样本适配。角色头属于本次实验改造，不是官方七源预训练能力。

七角色 v2 每 50 步保存检查点，仅按七声部验证集平均改善选择，选中第 400 步，选择指标为 +0.28 dB。另保留七段各 1.5 秒的最终测试音频，与训练及调参音频分别有至少 0.25、0.30 秒间隔；该最终测试只对从头启动的 v2 适用。旧双源和中断实验见过部分新测试时段，不能宣称同样的独立性。所有片段仍来自同一录音，短时间间隔不构成跨歌曲、跨录音或跨歌手泛化验证。[训练与检查点](D:/bili-ktv/.work/teyvat-voices/unmixx-finetune/7-source-v2/receipt.json)、[最终测试划分](D:/bili-ktv/.work/teyvat-voices/unmixx-finetune/test-benchmark/manifest.json)。

最终七声部测试按 24 kHz、固定角色头计分，不做身份重排：原混合平均 SI-SDR 为 -7.93 dB，模型输出为 -8.79 dB，改善为 **-0.86 dB**。将七段参考片段分别输入时，输出能量最大的角色头仅 **3/7** 与标注角色一致；正确角色头获得的能量占七路输出总能量约 11%–46%。这是固定输出的路由与泄漏检查，不是七角色识别准确率的全面评测。因此该微调版本不具备可验收的七角色分轨能力。[固定身份最终分数与泄漏](D:/bili-ktv/.work/teyvat-voices/unmixx-finetune/7-source-v2/final-test.json)。

另比较了两个基于各角色独唱字典的监督 NMF 基线，七声部验证均退步约 2.4 dB。[NMF 实验](D:/bili-ktv/.work/teyvat-voices/unmixx/nmf_cpu/README.md)。

## 固定参考提取与领唱预览

新增的 USEF-TFGridNet 固定参考提取在首轮七源验证中平均 SI-SDR 为 −7.998 dB，改善 −0.200 dB，仅 2/7 个目标改善。UNMIXX 独立参考前缀和前后拼接的固定身份七源改善分别为 −3.104／−2.938 dB，均未通过整曲应用门槛。[两曲试听与结果](D:/bili-ktv/output/voice-separation-review/reference-extraction.md)

目前另有 [七条整曲长度领唱预览](D:/bili-ktv/output/voice-separation-review/lead-timeline/README.md)，按已核验前景标签保留 93.06 秒，另外 127.590680 秒及淡入淡出互补信号单独保留在未解决人声轨。该产物是对齐的标注试听，合唱仍未拆开，不能视为七条正确分离轨。

进一步在原 WSJ0 权重上比较扩展参考与等长重复控制。各角色扩展素材为 4.34～8 秒，全部避开同曲验证及最终查询至少 0.2 秒。扩展组独唱平均 SI-SDR 为 +10.741 dB，优于原短参考 −1.363 dB 与重复控制 −3.013 dB；七源改善却为 −0.233 dB，0/7 目标改善，重复控制为 −0.202 dB、1/7。此次参考改进尚未转化为合唱分离能力。[完整对照](D:/bili-ktv/.work/multisong-voices/usef-reference-bank/README.md)。

USEF 参考对齐模块另做一次 300 步适配，其他参数保持冻结。按预定的两曲等权全声部验证选择 step 100；本曲七源 SI-SDR 为 −7.983 dB、相对混音改善 −0.184 dB，仅 2/7 目标改善。相较原权重的微小变化没有达到正确分轨要求，未进入最终查询或整曲推理。原权重基线的 192 项分数复现误差低于 1e−6 dB；全部 256 条阶段输出已独立复核。[完整适配报告](D:/bili-ktv/.work/multisong-voices/usef-att-adaptation/README.md)。

USEF 末个分离模块和输出层又完成固定 1200 步适配，训练之外的 244 项状态保持不变。所选第 1200 步的七源平均 SI-SDR 为 −8.023 dB、改善 −0.224 dB，0/7 个目标改善；独唱平均 SI-SDR 提高到 +12.849 dB。七路输出之间的最小绝对相关系数仍为 0.998343，说明独唱保真改善尚未转化为各角色的重叠分离。固定训练内混音也未出现可靠七源恢复，未进入最终查询或整曲应用。[方法、完整分数及试听](D:/bili-ktv/.work/multisong-voices/usef-separator-adaptation/README.md)。

## 环境与复现

本机 GPU 为 RTX 5070 Laptop 12 GB，PyTorch 2.14.0+cu130。模型推理使用 CUDA；NMF 明确为 CPU 基线。七角色训练峰值 allocated 显存约 8337 MiB，600 步约 310 秒。研究依赖与权重分别存入 `.work/teyvat-voices` 和 `.models` 下的实验目录，生产模型选择与原工程未作替换。

主要入口为 `unmixx/run.py`、`unmixx/tune.py`、`medleyvox/run_medleyvox.py`、`mossformer/run_baseline.py`、`ps4/run.py`、`unmixx-finetune/train.py` 和 `unmixx-finetune/final_test.py`。使用项目 `.venv/Scripts/python.exe -X utf8`；训练最终划分对应 `--sources 7 --steps 600 --output 7-source-v2`，不要覆盖已保存收据。

CAMPPlus、ERes2NetV2、WeSpeaker 及其等权相似度集成在本曲固定参考之外的 16 个片段上，自由最近邻匹配均为 16/16。但在《布虎记》第二段六个片段上，分别为 6/6、3/6、4/6、4/6；不能根据本曲结果把 ERes2NetV2 选为统一默认。CAMPPlus 在《布虎记》的最小正确匹配余量也仅约 0.00168，两曲片段长度不同，样本很少。声纹结果只用于辅助身份匹配，不生成隔离波形。[跨句声纹比较与限制](BUHU_SEPARATION_EXPERIMENT.md)。现有默认歌词聚类还有每性别最多四个身份及短簇过滤等约束；这解释了部分标签不足，不能据此推断解除数量限制就能获得七条独立声音。

用户提供的《布虎记》已建立六种 Vsinger 音色的参考片段、全部 15 组双声部混合及六声部混合基准，原曲合唱另作无逐源真值的试听实验；模型结果单独记录。两首歌曲的参考试听与模型输出入口见[试听索引](D:/bili-ktv/output/voice-separation-review/README.md)。

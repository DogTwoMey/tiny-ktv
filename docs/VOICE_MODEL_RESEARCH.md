# 《提瓦特民谣》本地七声线歌声分轨模型调研

核查日期：2026-09-24。本文说明模型能力、公开产物、本机实测及接入约束。两曲最终波形测试、七输出微调和参数选择分别见 [提瓦特实验报告](D:/bili-ktv/docs/TEYVAT_SEPARATION_EXPERIMENT.md)与[布虎记实验报告](D:/bili-ktv/docs/BUHU_SEPARATION_EXPERIMENT.md)；[试听索引](D:/bili-ktv/output/voice-separation-review/README.md)连接参考片段及全部模型输出。

**当前结论：尚未得到可验收的七条完整角色音轨。** 在已完成同一跨句最终测试的 UNMIXX 与 MedleyVox 中，UNMIXX 的双声部平均表现更好；其上下文集成改善了提瓦特七声部测试，但仍存在较大残余误差。布虎记六声部测试中，UNMIXX 直接推理优于同模型的上下文集成，说明不能仅按双声部成绩选择完整声部配置。

| UNMIXX 最终测试 | 双声部平均 SI-SDRi | 完整声部平均 SI-SDRi | 完整声部平均 SI-SDR |
| --- | ---: | ---: | ---: |
| 提瓦特，直接推理；21 组双声部／七声部 | +6.785 dB | +0.357 dB | −7.576 dB |
| 提瓦特，上下文集成；相同输入 | +7.883 dB | +1.050 dB | −6.883 dB |
| 布虎记，直接推理；15 组双声部／六声部 | +10.284 dB | +2.867 dB | −4.349 dB |
| 布虎记，上下文集成；相同输入 | +10.322 dB | +2.316 dB | −4.900 dB |

SI-SDRi 表示相对原混音的改善，SI-SDR 表示输出与已知源波形的接近程度，均越高越好。各行使用未用于训练的不同歌词片段构造人工混合；匿名输出仅在评分时做最优一一匹配。两曲片段长度不同，表中成绩不作跨曲难度排名，也不代表真实合唱的听感验收。[UNMIXX 全部最终结果](D:/bili-ktv/.work/multisong-voices/final-results/unmixx/receipt.json)与[MedleyVox 对照结果](D:/bili-ktv/.work/multisong-voices/final-results/medley/receipt.json)保留逐源分数。

## 目标与验收

交付目标是 **七条可独立试听、与原曲时间对齐的角色音轨**。每条应保留对应角色的独唱及重叠演唱，角色未出现时保持安静，并核查串音、漏声、声线变化与音质。七个标签、七个文件、七份重复混音或歌词时段切片，都不足以单独证明七声线已经正确分离。

模型分为两类：盲分离直接从混音估计若干匿名声源；目标提取利用指定声线参考音频或提示输出目标声音。声纹嵌入用于参考选择、角色匹配和跨片段检查，属于分轨流程的辅助环节。

本曲角色表、独唱参考区间和混合区间存于 [reference.json](D:/bili-ktv/.work/teyvat-voices/reference.json)。原 MV 画面已核查七角色身份及关键独唱段；画面与字幕不能证明音频中没有伴唱。用户指定的百度百科页面在本次环境未成功读取，因此不将其标成已读取证据；现有角色和片段验证依据 [原发布视频](https://www.bilibili.com/video/BV1NRnSzHEdu/)。

原作者公开资源也做了有界核查：目前只确认提瓦特作者标注的伴奏分享，尚未核实两曲原版逐角色干声或工程。布虎记公开评论中的制作说明将六位 Vsinger 同时列为演唱与和声，进一步说明领唱标签不能代替声学纯度证据；它没有给出逐秒和声角色或原始分轨。作者主页和完整评论读取受限，不能据此断言源轨不存在。[核查范围与公开来源](D:/bili-ktv/.work/multisong-voices/official-stem-audit.md)。

## 可运行分轨模型

以下九组预训练模型配置、共十一个检查点均已在本机实际推理；USEF-TFGridNet 包括三个官方训练域权重。PS4 与 WeSep 属于同一 BSRNN/ECAPA 架构的不同权重。声纹嵌入模型不计入这些波形模型。

| 模型 | 输入与输出 | 已核查产物和本机状态 |
| --- | --- | --- |
| **UNMIXX，ICASSP 2026** | 24 kHz 单声道；固定两路匿名歌声；不接收参考声线 | 官方歌唱预训练约 4.10 MB、951,319 参数。已在 RTX 5070 Laptop GPU 生成双轨、测试上下文和递归。对部分双声部混合有效；七源递归尚未得到干净七轨。[官方代码与权重](https://github.com/jihoojung0106/unmixx)、[本地审计与结果](D:/bili-ktv/.work/teyvat-voices/unmixx/REPORT.md) |
| **MedleyVox / Cyru5 iSRNet** | 24 kHz 单声道；固定两路匿名歌声；卷积 TasNet + 频谱超分辨网络 | 原论文作者提供架构与训练代码，Cyru5 提供社区训练权重；本次实测 `singing_librispeech_ft_iSRNet`，234.34 MB、20.86M 参数，EMA 全部 369 个张量严格匹配。Windows CUDA 已成功运行。[权重](https://huggingface.co/Cyru5/MedleyVox)、[推理代码](https://github.com/SUC-DriverOld/MedleyVox-Inference-WebUI) |
| **MossFormer2 SS 16K** | 16 kHz 单声道；两路匿名语音 | 官方权重 670.35 MB，已完成四组歌唱混音和三个原曲片段 GPU 实测。语音训练定位与本曲歌唱存在领域差异；长音频窗口间还须处理声源交换。[官方工具包](https://github.com/modelscope/ClearerVoice-Studio)、[权重](https://huggingface.co/alibabasglab/MossFormer2_SS_16K)、[本地收据](D:/bili-ktv/.work/teyvat-voices/mossformer/README.md) |
| **PS4** | 16 kHz 混音 + 独立注册片段；每次输出一个目标说话人 | 官方自包含 BSRNN/ECAPA 推理脚本，权重 282.75 MB。已为七角色准备注册片段并运行 GPU；本曲多数已知源测试未改善，不能按参考片段数量直接视为七轨成功。[官方代码](https://github.com/TaurenMountain/PS4)、[权重](https://huggingface.co/TaurenMountain/PS4)、[本地评分](D:/bili-ktv/.work/teyvat-voices/ps4/benchmark-receipt.json) |
| **SepFormer Libri3Mix** | 8 kHz 单声道；固定三路匿名语音；全角色任务递归为九叶 | 官方权重固定 revision `1f2d824e2333aec9e60d0030fb144885c1afc426`，合计 113.41 MB，已严格加载并在 CUDA 完成两曲首轮人工混合。统一 16 kHz 评分；七／六声部平均 SI-SDR 为 -8.05／-4.85 dB，原幅值输出存在显著增益偏差。该轮未跑原曲合唱。[官方权重](https://huggingface.co/speechbrain/sepformer-libri3mix/tree/1f2d824e2333aec9e60d0030fb144885c1afc426)、[本地方法和收据](D:/bili-ktv/.work/teyvat-voices/sepformer/README.md) |
| **WeSep ECAPA-BSRNN** | 16 kHz 混音 + 参考片段的 80 维 fbank；每次输出一个固定参考目标 | 官方归档 261.57 MB、27.62M 参数，751/751 张量严格加载，CUDA 峰值 allocated 约 791 MiB。与 PS4 共有 751 个同形状张量，其中 530 个值不同。完成两曲首轮验证、布虎跨句最终测试及真实合唱；布虎最终双声部改善 +0.568 dB、六声部改善 -0.038 dB，未达到正确分轨。[官方代码](https://github.com/wenet-e2e/wesep/tree/99eca54b60300d39b9353d93cf285a14bba37854)、[来源与实际结果](D:/bili-ktv/.work/multisong-voices/wesep/README.md) |
| **AuK-Flash** | 24 kHz 生成式音频编辑；本次测试混音与独立声线参考两个输入 | 已用原精度 Qwen/DiT 文件映射适配在 CUDA 完成单唱与双曲八例；四个双人目标提取相对混音下降 1.116–6.159 dB。该参考提示未通过，未运行整曲七轨。[模型](https://huggingface.co/tencent/AuK-Flash)、[八例试听与评分](D:/bili-ktv/output/voice-separation-review/auk-reference.md) |
| **Duet diffusion** | 24 kHz 单声道歌声先验；已测双源及七／六源 | 作者 5.094 GB checkpoint 的 1503 项状态严格匹配，4.244 亿参数；CUDA 完成双源四配置及七／六源直接分离。400 步直接分离的平均 SI-SDRi 为提瓦特 −1.458 dB、布虎记 −0.989 dB，分别仅 2/7、2/6 路改善，尚未通过。[作者项目](https://github.com/iamycy/duet-svs-diffusion)、[试听与评分](D:/bili-ktv/output/voice-separation-review/duet-diffusion.md) |
| **USEF-TSE / USEF-TFGridNet** | 8 kHz 混音与独立参考波形；交叉注意力提取单个目标 | 官方 WSJ0-2mix、WHAM、WHAMR 三组权重各 188.05 MB，15.642M 参数、290 项状态严格匹配。CUDA 共完成 192 个目标。WSJ0-2mix 在本验证最好，但七／六源平均 SI-SDRi 仍为 −0.200／−0.512 dB，分别仅 2/7、2/6 个目标改善；另外两组均更低。[官方实现](https://github.com/ZBang/USEF-TSE)、[本地方法与结果](D:/bili-ktv/.work/multisong-voices/usef-tse/README.md) |

UNMIXX 公开 forward 的末端 mixture-consistency 存在声源轴处理问题，本地同时保留原结果与一行修正结果，并在报告中区分。MedleyVox 的原始研究架构、社区训练权重与推理包装分别记录来源。

WeSep 另完成两曲 13 个已注册角色的歌唱微调：51.38 秒查询素材，训练参考与查询分开，全部既有验证／最终查询保留。冻结 ECAPA，先以归一化波形误差运行 300／1200 步，再做一次仅更换为官方 SI-SDR 目标的 1200 步对照。后者七／六声部改善为 +0.020／+1.297 dB，优于波形误差目标的 −0.272／−0.184 dB，但三轮均由双曲完整声部验证选回未训练的 step 0，未采用微调权重。[区间依据、实际配置与全部检查点](D:/bili-ktv/.work/multisong-voices/wesep-finetune/README.md)。

## 本曲波形测试

已知真值测试由本曲七个不同独唱片段构建：每段两秒、24 kHz、每源 RMS 0.04，组成四组双源混合与一组七源混合。来源与全部文件哈希见 [基准 manifest](D:/bili-ktv/.work/teyvat-voices/separation-benchmark/manifest.json)。这些真值是所截取的源波形，可能保留原录音残余；它们不等于原曲合唱的录音室干声。

以下两个模型使用相同 [SI-SDR 实现](D:/bili-ktv/.work/teyvat-voices/separation_metrics.py)，统一重采样到 16 kHz 评分。正提升代表优于直接使用混音；对匿名输出仅在评分时取最佳一一匹配，不使用真值修改波形。

| 双源组合 | MedleyVox SI-SDRi | MossFormer2 SI-SDRi |
| --- | ---: | ---: |
| 茜特菈莉 / 丝柯克 | +1.59 dB | −1.07 dB |
| 丝柯克 / 嘉明 | +2.18 dB | +1.61 dB |
| 荧 / 胡桃 | +2.53 dB | +0.16 dB |
| 凯亚 / 蒂莱尔 | +12.54 dB | +13.98 dB |
| 四组均值 | **+4.71 dB** | **+3.67 dB** |

这张小样本表用于显示声线组合差异，不宣称通用排行榜。UNMIXX 的公开基线、声源轴修正、填充上下文与微调设置分别保留在统一汇总中；24 kHz 与 16 kHz 评分、盲分离与参考条件目标提取应分开比较。

MedleyVox 三层递归产生八个叶音轨，再为七个已知源各选不同的输出，结果如下。完整分配、额外叶能量、所有输出的求和误差与文件哈希见 [递归评分](D:/bili-ktv/.work/teyvat-voices/medleyvox/metrics-recursive.json)。

| 递归输入上下文 | 七源平均 SI-SDR | 平均 SI-SDRi | 优于混音的源数 |
| --- | ---: | ---: | ---: |
| 原长两秒 | −7.17 dB | +0.63 dB | 5 / 7 |
| 对称零填充至六秒 | −12.64 dB | −4.85 dB | 1 / 7 |
| 循环填充至六秒 | −7.30 dB | +0.50 dB | 6 / 7 |

双路模型递归后的七源恢复能力明显不足。原曲 24–30、111–119、174–190 秒已输出匿名双轨，保存在 [MedleyVox 输出目录](D:/bili-ktv/.work/teyvat-voices/medleyvox/outputs)。原曲这些段落没有分离干声真值，必须进一步试听和检查串音；合成测试分数与听感验收分别记录。

原始双声道另做了固定区间核查：13 个独唱片段多数接近居中，角色间左右幅度与相位分布重叠；提瓦特 174–190 秒、布虎 91–99 秒合唱的侧声道能量占比分别为 18.80% 和 8.57%。这些立体声线索可以保留为辅助，但当前没有发现稳定的七／六角色空间布局，不能仅靠左右位置完成分轨。[方法、逐区间数值和来源哈希](D:/bili-ktv/.work/multisong-voices/stereo-layout.json)。

## 参考歌手提取与后续候选

**Singer-Informed Vocal Source Separation（2026-08）** 在独唱/二重唱混合中，以歌手参考音频的嵌入条件化 Open-Unmix。公开配置为 44.1 kHz 单声道、6 秒训练片长；NetSV 使用两层 GRU 生成 32 维条件，官方预计算脚本使用约三秒参考。一次目标提取与残余声音的设置，不构成七声部合唱验证。[论文](https://arxiv.org/abs/2608.14516)、[官方仓库](https://github.com/jocelynxu01/singer-separation-paper)。

官方 Drive 产物确实公开：Clean NetSV 为 236,961 字节，已安全加载并严格匹配全部八个张量；拼接 λ=0.1 分离权重为 28,413,959 字节。但截至固定提交 `71f365be86fca580e208146b767a3cd24f5c5f0d`，完整公开源代码未定义训练脚本调用的 `OpenUnmix_Embedding` 与 `OpenUnmix_FiLM`，旧 gitlink 也只解析到标准 Open-Unmix。因此目前缺少与已发布权重一致的条件分离实现；不能凭张量形状猜出网络并称为官方复现。源代码、历史与小型权重核验见 [审计报告](D:/bili-ktv/.work/teyvat-voices/unmixx/singer-audit/REPORT.md)，对应 [公开 model.py](https://github.com/jocelynxu01/singer-separation-paper/blob/71f365be86fca580e208146b767a3cd24f5c5f0d/open-unmix-pytorch/openunmix/model.py)。

**SAM Audio** 支持文本、视觉及时间区间提示，值得探索角色独唱区间对目标提取的帮助。官方要求先申请 Hugging Face 权重访问并登录，small 主检查点约 5.1 GB，使用 SAM 自定义许可；本次未取得本机推理证据。提示接口本身不保证能区分同歌手扮演的不同角色。[官方设置与接口](https://github.com/facebookresearch/sam-audio)、[small 权重清单](https://huggingface.co/facebook/sam-audio-small/tree/main)。

本地准备脚本现已增加 Windows Job 进程组监护、失败收据、禁止覆盖和输出长度／有限值检查；8 项 CPU 模拟测试通过，真实缺资产探针也验证了成员关系及失败退出。测试未导入 Torch 或 SAM 模型，不能证明实际依赖兼容或分离效果。用户已完成本机登录；最新带凭据请求固定配置返回 403 / GatedRepo，服务端说明模型作者已拒绝访问申请。需要重新获得作者授权，才能取得配置、锁定辅助资产并开展实测。[准备情况与验证证据](D:/bili-ktv/.work/multisong-voices/sam-audio-preflight/README.md)。

**AuK-Flash** 已完成整套 17 个运行文件、18.748 GB 的本地获取与校验。完成保持权重与精度的 Qwen/DiT 文件映射适配后，已在 CUDA 成功生成 2 秒单唱控制：SI-SDR 8.536 dB，峰值分配显存 8.481 GiB。双曲八例完成且独立复核；四例双人目标提取的 SI-SDRi 全为负（−1.554、−6.159、−1.116、−2.180 dB），当前身份提示未通过，未扩展到七轨。此前真实 VAE 在 CUDA 完成四个单唱编解码控制：SI-SDR 8.60–12.28 dB，均无时长误差或整体延迟，但只反映编解码失真。Qwen 编码器的研究许可另有限制；详细版本、资源及调用边界见 [AuK 可行性核查](D:/bili-ktv/docs/AUK_FEASIBILITY.md)。

**Duet diffusion** 已完成作者权重获取、安全元数据检查、严格加载和两曲参数实验。双源基线及三组单因素对照固定种子、100 步；缩短补零让提瓦特双人平均改善至 +0.634 dB，但布虎记降至 −0.332 dB，四配置均未通过原共同门槛。随后按各曲双源验证选择配置，在冻结的跨句七／六源测试上运行一次：100 步七源输出未通过有限值检查；对原采样器的高噪声线性项分析支持增加步数以减小单步扰动，400 步时两曲均稳定生成，但 raw 平均 SI-SDR 为 −9.391／−8.206 dB，SI-SDRi 为 −1.458／−0.989 dB，仍未达到分离要求。输出索引由评分阶段用真值匹配，不能当作模型识别角色。直接多源的 41 个相关文件、248 项数值已独立复核，最大差异约 7.99e−15；尚无人工听感验收。[完整运行与参数记录](D:/bili-ktv/.work/multisong-voices/duet-diffusion-audit/README.md)。[论文](https://sdx-workshop.github.io/papers/Yu.pdf)中的主要采样成绩包含按真值从多个候选中选择，不能直接视作真实分轨能力。MedleyVox 原始训练路线另见[作者项目](https://github.com/jeonchangbin49/MedleyVox)。

另一次 Duet 试验把各角色独立的 1.8 秒注册片段作为时间前缀条件，参考与该曲所有最终查询区间互斥，评分仅使用前缀之后的查询音频。原作者条件采样函数、固定种子、400 步及每步两次 resample 均保持冻结；两曲各运行一次，共保存 26 条 raw/post WAV。按参考指定的固定角色索引评分，提瓦特／布虎记的 raw 平均 SI-SDRi 为 **−7.738／−9.429 dB**，改善数 **0/7、0/6**。允许真值重排后的诊断改善仍为 −2.924／−2.508 dB，因此既未保持指定身份，也未形成可靠的匿名分离。提瓦特同时改变了补零长度，不能把差异单独归因于参考条件。该实验未通过，不应用于整曲角色轨道。[固定角色评分与独立诊断](D:/bili-ktv/.work/multisong-voices/duet-diffusion-audit/reference-conditioned-control/metrics.json)。

## 固定参考提取与整曲领唱预览补充

2026-09-24 新增公开模型 USEF-TSE / USEF-TFGridNet 的 64 个固定目标提取。官方 WSJ0-2mix 权重直接接收混音和参考波形，本机 290 项状态严格匹配；首轮验证中提瓦特／布虎记双声部平均改善 +0.264／+3.310 dB，但七／六声部改善 −0.200／−0.512 dB，各只有两个目标改善。8 kHz 输出还存在频率上限，当前检查点未通过整曲应用门槛。[来源、精度及复现](D:/bili-ktv/.work/multisong-voices/usef-tse/README.md)

随后按相同冻结查询和参考比较官方噪声、混响域权重，各新增 64 个输出。WHAM 的七／六源改善为 −20.464／−3.232 dB，WHAMR 为 −19.979／−4.287 dB；这两组权重没有改善本任务。三组共 192 个文件、576 项数值独立复算通过，最大差异为 2.84e−14 dB；未继续进入最终测试或整曲推理。

UNMIXX 另测了独立注册参考在查询前方或前后拼接的两种上下文设置，只用参考区间重建误差选路，裁回查询后按固定身份评分，共 102 条输出。前缀设置在提瓦特／布虎记的七／六源改善为 −3.104／−0.866 dB，前后设置为 −2.938／−0.642 dB；两者均未通过。参考片段重建正确不能证明查询中身份保持一致。[逐角色试听与比较](D:/bili-ktv/output/voice-separation-review/reference-extraction.md)

另外已导出与原曲时间对齐的七条提瓦特、六条布虎记领唱预览，另各保留一条未解决人声轨。它们按已核验的前景标签路由原片段，标签覆盖 93.06／47.70 秒；合唱与其余区间仍在未解决轨。保存后逐样本验证角色轨与未解决轨之和重建原人声，最大误差低于 3e−8，但这只验证渲染正确，不构成声线分离成绩。[整曲领唱试听与覆盖](D:/bili-ktv/output/voice-separation-review/lead-timeline/README.md)

USEF WSJ0 另完成参考覆盖对照：13 个角色各取 2.5～8 秒已核验前景素材，排除同曲全部验证／最终查询及各侧 0.2 秒；等长控制组按相同分段布局重复原 1.8 秒注册参考。两条件各生成 64 条，模型、查询和固定身份评分保持不变。扩展／重复组的七源 SI-SDRi 为 −0.233／−0.202 dB，六源为 −0.771／−0.559 dB，均未通过。提瓦特独唱绝对 SI-SDR 从短参考 −1.363 提升到扩展参考 +10.741 dB，说明参考覆盖影响独唱保真，但尚未解决多源重叠。[参考库、对照与逐角色结果](D:/bili-ktv/.work/multisong-voices/usef-reference-bank/README.md)。

USEF 又完成一次固定 300 步的参考对齐适配：只更新 `att` 的 82,893 参数，分离网络及其余状态冻结。复用两曲 51.38 秒训练查询和独立短参考，全部验证／最终查询隔离；每隔 100 步按原 64 个固定角色目标验证，包含原权重 step 0。选中 step 100，两曲全声部平均 SI-SDRi 仅提高 0.00622 dB；提瓦特／布虎记分别为 −0.184／−0.515 dB，均只有两个目标改善，未通过后续测试门槛。独立复核覆盖 256 条输出、768 项数值，并确认所选权重除 20 个 attention 张量外逐项完全一致。[方法、结果与试听](D:/bili-ktv/.work/multisong-voices/usef-att-adaptation/README.md)。

另以原 WSJ0 权重做已知目标参考诊断：把两个验证混音的各自真值片段直接当作参考，共 13 次提取。该设置故意使用查询答案，**不属于可部署分离成绩或角色识别证据**。提瓦特／布虎记的七／六源改善仍为 −0.282／−0.685 dB，正向目标为 0/7、2/6；即使提供这个参考，当前配置仍未恢复声部。这不是数学上界，也不足以证明失败根因，但不支持把后续工作仅限于增加参考覆盖。[诊断及限制](D:/bili-ktv/.work/multisong-voices/usef-oracle-reference/README.md)。

USEF 的末个 GridNet 分离块与输出层随后完成 1200 步适配，共更新 2,596,559 参数，244 项其他状态逐位冻结。按原规则选中第 1200 步，七／六源 SI-SDRi 为 **−0.224／+0.989 dB**，改善数 **0/7、4/6**；四个检查点共 256 条输出和 768 项评分已独立复核。提瓦特独唱重建改善，但七源输出仍高度相似，未达到分轨门槛。另对训练池中的固定全员混音比较原始和终点权重，作为训练内诊断；它不改变验证选择，也不证明独立泛化。[分离模块适配与试听](D:/bili-ktv/.work/multisong-voices/usef-separator-adaptation/README.md)。

**QuarkAudio-UniSE** 于 2026-09-29 完成真实 CUDA 推理：固定版本的 WavLM、Llama 自回归模型和 BiCodec 使用隔离 Transformers 4.48.3 环境运行，主模型 343 项状态完整匹配，编解码器的确定性缓存量和整数计数器兼容处理另行记录。两曲共完成 6 条独唱／双声部控制、13 条全角色混合输出和 2 条独唱编解码对照，均为两秒验证素材。七／六角色平均 SI-SDRi 为 **−34.005／−47.058 dB**，改善目标为 **0/7、0/6**；未达到当前波形保真要求。生成式编解码本身也改变波形，不能用此分数单独推断身份、音高或歌词正确率；尚未通过听感验收，也未据此更换默认模型。[实测、复现命令与逐角色试听](D:/bili-ktv/.work/multisong-voices/quark-inference/README.md)；[固定资产与依赖准备记录](D:/bili-ktv/.work/multisong-voices/candidate-refresh/README.md)。

补充的 [同源声纹与音高诊断](D:/bili-ktv/.work/multisong-voices/quark-inference/diagnostics-01/README.md) 复用 Quark 与 USEF 输出，统一带宽并加入干净查询、原混音和编解码对照。Quark 七／六角色的 pYIN 音高轨迹一致率为 24.34%／12.88%；独唱与编解码控制保留更多声线和旋律信息，不能仅以原始 SI-SDR 解释全部失真。CAM++／ERes2NetV2 对《布虎记》干净查询均仅命中 3/6，当前短参考声纹诊断不足以单独验收身份。两秒人工混合的数值诊断尚不能证明整曲歌词、角色内容或重叠演唱正确。

Quark 的 [嘉明连续上下文控制](D:/bili-ktv/.work/multisong-voices/quark-inference/context-02/README.md) 又比较了同一两秒查询的循环、静音补齐和自然五秒上下文。六条 CUDA 输出的前缀评分没有跨指标一致改善，尚无依据将补齐方式调整推广为七角色分离优化。实验同时记录了 BiCodec 五秒输入直接重建为 4.98 秒的帧长度约束，保留实际输出长度。

## MedleyVox 复现与许可

推理代码固定为 `SUC-DriverOld/MedleyVox-Inference-WebUI@16a2f1d484226b6774439e13bc354f8ef1e7b240`，MIT；社区权重固定为 `Cyru5/MedleyVox@5c9e4e0d909e5a006c992b3422901ed416f4e57f`，CC-BY-4.0。权重 SHA-256 为 `a46b206f4185cd01639cb7ce791a4d50bae2833b02483e6e3de85bc03938e820`。源码、配置、模型与许可证记录见 [model-source.json](D:/bili-ktv/.work/teyvat-voices/medleyvox/model-source.json)。

隔离安装 `asteroid==0.7.0`、`asteroid-filterbanks==0.4.0`、`pyloudnorm==0.1.1`、`future==1.0.0`，复用现有 CUDA PyTorch。实验副本仅裁剪 `utils/__init__.py` 的训练/UI 导入，网络结构保持与权重匹配。使用官方 −24 LUFS 前处理、Asteroid `separate` 的整体增益缩放及恢复原响度，输出 FLOAT WAV；求和一致性采用保存后的原始幅度计算，不另做增益拟合。`praat-parselmouth` 已落入隔离目录但裁剪后的最小推理入口不依赖它。

[run_medleyvox.py](D:/bili-ktv/.work/teyvat-voices/medleyvox/run_medleyvox.py) 中 `load_model()` 返回 CUDA 模型，`separate(model, mono_24k_array)` 返回 `[2, T]`。四个双源加三个原曲片段的峰值 allocated 显存为 3553 MiB；预热后两秒输入约 0.04 秒，16 秒输入约 0.21 秒，数值仅适用于本机本批次。[运行收据](D:/bili-ktv/.work/teyvat-voices/medleyvox/result.json)、[四组统一评分](D:/bili-ktv/.work/teyvat-voices/medleyvox/metrics-shared.json)。

UNMIXX 及 Singer-Informed 根目录未发现覆盖新增研究代码和权重的明确统一许可；后者内含的 Open-Unmix MIT 不能自动代表全部新增资产。MossFormer2 工具包与 PS4 模型卡标 Apache-2.0。下载与本地评测已保存独立来源收据，产品打包仍应按具体文件保留相应许可与署名。

## 附录：角色匹配的四类声纹模型

声纹模型输出身份嵌入，不产生分离波形；相似度高也可能是残余串音所致。它们适合帮助选参考和检查匿名音轨，不能替代波形真值与试听。

固定参考下，CAMPPlus、ERes2NetV2、WeSpeaker 与三者等权相似度集成在提瓦特 16 个片段上均为 16/16；在布虎记六个跨句片段上分别为 6/6、3/6、4/6、4/6。CAMPPlus 最小正确匹配余量仅 0.00168，两曲片段长度不同，不能合并成通用准确率；尤其现有反例不支持将 ERes2NetV2 设为统一默认。[逐片段声纹比较](D:/bili-ktv/.work/multisong-voices/voice-matching.json)。

| 模型 | 本曲辅助定位 | 公开产物 |
| --- | --- | --- |
| CAM++ 中文/英文 advanced | 轻量中文声纹基线 | ONNX 约 28.3 MB；[导出权重](https://huggingface.co/csukuangfj/speaker-embedding-models/resolve/main/3dspeaker_speech_campplus_sv_zh_en_16k-common_advanced.onnx) |
| ERes2NetV2 中文 common | 互补的短片段身份特征 | ONNX 约 71.4 MB；[导出权重](https://huggingface.co/csukuangfj/speaker-embedding-models/resolve/main/3dspeaker_speech_eres2netv2_sv_zh-cn_16k-common.onnx)、[论文](https://arxiv.org/abs/2406.02167) |
| WeSpeaker CN-Celeb ResNet34-LM | CN-Celeb 包含歌唱类别，提供不同训练域的参照 | ONNX 约 26.5 MB；[官方权重](https://huggingface.co/Wespeaker/wespeaker-cnceleb-resnet34-LM)、[预训练说明](https://github.com/wenet-e2e/wespeaker/blob/master/docs/pretrained.md) |
| ECAPA-TDNN | 成熟的互补身份嵌入 | SpeechBrain VoxCeleb 约 89.1 MB，Apache-2.0；[模型卡](https://huggingface.co/speechbrain/spkrec-ecapa-voxceleb) |

前三种 ONNX 输入为 16 kHz 单声道、80 维 Kaldi FBank，25 ms 帧长、10 ms 帧移、`dither=0`，每段逐频带减时间均值。CAM++/ERes2NetV2 使用浮点波形和 `povey` 窗；WeSpeaker 使用波形乘 32768 和 `hamming` 窗。实际模型输入名称与 provider 应从加载会话读取。[3D-Speaker 特征实现](https://github.com/modelscope/3D-Speaker/blob/main/speakerlab/process/processor.py)、[WeSpeaker ONNX 推理](https://github.com/wenet-e2e/wespeaker/blob/master/wespeaker/bin/infer_onnx.py)。

3D-Speaker 代码为 Apache-2.0，但不同来源的导出权重仍需各自保留模型卡。WeSpeaker 官方说明遵循对应数据集许可，而 CN-Celeb ResNet34-LM 模型卡标 Apache-2.0、CN-Celeb 数据页标 CC-BY-SA-4.0；分发时应确认具体权重适用声明。[3D-Speaker](https://github.com/modelscope/3D-Speaker)、[CN-Celeb](https://www.openslr.org/82)。

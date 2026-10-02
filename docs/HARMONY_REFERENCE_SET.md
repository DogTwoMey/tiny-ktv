# 和声参考集与质量验收

使用 `scripts/evaluate_harmony_set.py` 复算清单中的已保存分析。清单以音频 SHA-256 绑定素材；运行不会下载模型或启动推理。结果逐曲保存 root、triads、triads_inv、tetrads、overseg、underseg、N 时长、原始模型 evidence 以及可取得的参数和耗时。缺失的证据字段保留 null，缺失模型标为 unmeasured。

```powershell
.\.venv\Scripts\python.exe scripts\evaluate_harmony_set.py docs\harmony-reference-set.json --output harmony-baseline.json
```

`docs/harmony-reference-set.json` 为 12 首歌曲的准备清单。填写拥有使用权的本地素材路径、授权类别、音频哈希、人工 LAB 标注路径和分析 JSON 路径。路径相对清单目录。每首可覆盖多类；校准集与验收集分别覆盖六类，每类至少两个片段。清单未齐备或模型未测时 `baseline_complete=false`。

人工标注在原调原速的真实音频秒数上完成，区间连续、递增、半开且无重叠。明确写出 N，不把空洞隐式视为人工确认的无和弦。短争议片段由听审者记录起止、根音、性质、低音、证据和争议；自动拍点仅为定位参考。等音拼写由 mir_eval 音级规则归一；比较转位时保留斜杠低音。

校准素材用于调整参数，验收素材独立封存。模型版本、权重摘要、实际设备、参数和耗时须来自对应运行记录。参考集完整后冻结各指标阈值及脚本版本，再比较候选算法；当前 thresholds 为 null。

拍点后续需人工时间标注，分别报告时间容差内的 precision/recall/F1、重拍相位和漏拍/多拍。局部调性需标注区间、大小调、转调点及争议，分别报告时长加权调性正确率与边界误差；这两类指标须在 H03 前明确容差并建立夹具。

当前清单为待准备状态。合成信号测试验证评估和存储逻辑；产品识别质量由人工参考集和听审结果验收。

# CREMA 和弦模型接入计划与执行记录

## 已接入流程

CREMA 复用现有音源选择、异步任务、取消、源文件指纹、修订检查、独立模型副本、和弦校正、试听、MIDI / JSON 导出及工程 ZIP 保存流程。前端模型选择、分析请求和已保存结果切换均支持 `crema`。

## 本机运行配置（2026-09-28）

| 项目 | 已验证配置 |
| --- | --- |
| 官方源码 | [bmcfee/crema@051c916](https://github.com/bmcfee/crema/tree/051c91697fd16856a0a1019cc06ee1f11fb52c5f) |
| 模型目录 | `.models/harmony/crema` |
| 运行环境 | WSL2 Ubuntu 26.04，Python 3.11.15，`.venv-linux` |
| 核心依赖 | TensorFlow 2.21.0、tf-keras 2.21.0、NumPy 1.26.4、scikit-learn 1.5.2、setuptools 80.9.0 |
| 设备 | RTX 5070 Laptop GPU，网络的四个输出均位于 `/GPU:0` |
| 模型版本 | `a4c7d57.0` |
| 资源与依赖校验 | [本机安装记录](HARMONY_MODEL_INSTALL.md)，实际环境见 `requirements.lock` |

worker 在进程启动时将隔离环境中的 `nvidia/*/lib` 和 `/usr/lib/wsl/lib` 加入动态库搜索路径，然后重启自身，使 TensorFlow 能装载 CUDA 库。旧 Keras API 由 `tf_keras` 提供；旧网络的初始化在 CPU 上执行，完整网络显式放在 GPU 上推理，保留官方特征提取、网络、权重和 JAMS 解码。GPU 失败直接终止任务。

Windows 主进程通过 `wsl.exe --exec` 调用隔离解释器；盘符路径转换为 `/mnt/<drive>/...`，包含空格的路径使用独立 argv。默认发行版为 `Ubuntu`，可用 `BILIKTV_CREMA_WSL_DISTRO` 指定；源码目录可用 `BILIKTV_CREMA_ROOT` 指定。该运行方式要求本机盘符路径。

## 阶段完成情况

1. **依赖与权重：已完成。** 官方四个资源已下载，完整模型可输出 JAMS `chord` 注释；GPU 输出与上游 `predict` 的短音频结果一致。
2. **隔离推理与转换：已完成。** worker 输出有界 JSON，保留置信值、Harte 扩展、转位低音和 `N/X`。主进程检查大小、片段数量、有限数值、置信值范围、排序与重叠；末端按歌曲时长裁剪，空白补 `N`。
3. **API 与保存：已完成。** CREMA 的分析、切换和模型状态已注册；五种模型副本可共同导出并重新导入工程。就绪状态要求一次成功 GPU 烟测生成的 `ready.json`，并核对权重与依赖锁的哈希。
4. **界面：已完成。** CREMA 显示“模型置信值”，频谱显示“模板匹配度”，其他模型显示待核对。CREMA 使用自己的置信值语义，不套用频谱的 0.77 阈值。重新分析采用页面内确认框。
5. **真实歌曲调用：已完成。** 本机 192.214785 秒歌曲伴奏经分析接口生成 97 个片段，独立保存 CREMA 副本；原四种分析副本逐一核对保持完整，试听支持 HTTP Range。实际前端点击“重新分析歌曲”→“开始分析”后任务再次完成，页面显示 CREMA 和 97 个片段，无错误提示。

## 复测与就绪标记

在项目目录执行以下 PowerShell 命令；输入是本机已保存的四秒合成 WAV。成功后 worker 写出 `ready.json`，供模型状态检查使用。

```powershell
wsl.exe -d Ubuntu --exec /mnt/d/bili-ktv/.models/harmony/crema/.venv-linux/bin/python /mnt/d/bili-ktv/biliktv/harmony_model_worker.py crema-probe /mnt/d/bili-ktv/.models/harmony/crema /mnt/d/bili-ktv/.models/harmony/smoke.wav /mnt/d/bili-ktv/.models/harmony/crema/worker-smoke.json
```

更换模型资源、环境或 WSL 发行版后重新复测，再运行项目 `start.cmd` 并重新载入页面。就绪标记证明记录的环境已通过推理；运行时仍会检查 GPU 并传播失败。

## 后续识别质量验收

选取带人工和弦标注的歌曲，固定音源，记录标签、边界误差、转位、`N/X`、耗时及显存，并人工试听重点片段。再与 ChordMini、ChordFormer 和频谱结果比对，决定默认模型。当前验证覆盖调用、数据和保存链路，识别准确率尚待该验收。

官方仓库 `LICENSE.md` 为 BSD 2-Clause，`setup.cfg` 元数据标注 ISC；发布模型资产前需要确认适用条款。本机隔离模型目录不随程序分发。

## 上游依据

- [CREMA ChordModel 与 JAMS 输出](https://github.com/bmcfee/crema/blob/main/crema/models/chord.py)
- [官方资源装载实现](https://github.com/bmcfee/crema/blob/main/crema/models/base.py)
- [TensorFlow 的 WSL / CUDA 安装说明](https://www.tensorflow.org/install/pip)
- [TensorFlow 2.21 GPU 库装载问题](https://github.com/tensorflow/tensorflow/issues/113541)

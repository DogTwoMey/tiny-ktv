# 和弦模型本机安装记录

2026-09-25 在 Windows x64、NVIDIA GeForce RTX 5070 Laptop GPU（CUDA 能力 12.0）上验证。模型源码、权重和独立 Python 环境位于项目忽略目录 `.models/harmony/`，不会随 Git 提交或程序包分发。

| 模型目录 | 官方源码提交 | 环境 |
| --- | --- | --- |
| `chordmini` | [ptnghia-j/ChordMini `aa6e3a8`](https://github.com/ptnghia-j/ChordMini/tree/aa6e3a8d7b017f082fd2aaff9329d5c26af49c03) | Python 3.11.15、PyTorch 2.9.1+cu128、上游 `requirements.txt` |
| `chordformer` | [mwaseemrandhawa/ChordFormer `77bec51`](https://github.com/mwaseemrandhawa/ChordFormer/tree/77bec5136503c406e34f223f2c9b013f24c80862) | Python 3.11.15、PyTorch 2.9.1+cu128、NumPy 1.24.3、librosa 0.9.2、mir_eval 0.8.2、setuptools 80.9.0 等 |

ChordFormer 五个权重来自同一官方仓库的[历史提交 `3da11c0`](https://github.com/mwaseemrandhawa/ChordFormer/tree/3da11c078c802b3f5a2ff0f6f8ec184a41537844/cache_data)；当前源码提交删除了 `cache_data/`。浅克隆需先运行 `git fetch --unshallow`，再用 `git restore --source=3da11c078c802b3f5a2ff0f6f8ec184a41537844 --worktree -- cache_data` 取回这些官方历史文件。[PyTorch 对本机 sm_120 GPU 的支持始于 CUDA 12.8 构建](https://discuss.pytorch.org/t/pytorch-support-for-sm120/216099/84)；`mir_eval` 0.7 在 NumPy 1.24.3 下调用已移除的 `np.int`。本机使用上表版本并完成实际推理验证。

## 权重校验

| 文件 | 字节 | SHA-256 |
| --- | ---: | --- |
| `chordmini/checkpoints/btc_model_best.pth` | 35,942,692 | `e0a12ca6d881f81e01dfb459b4836ec7dac8d8f87b0170a412b5807256b3a1fc` |
| `chordmini/checkpoints/2e1d_model_best.pth` | 27,523,646 | `ecc3de5e7b5b4affdd8e903106e11c24440631e5f43cf22d2a5975b3f160229a` |
| `chordformer/cache_data/chordformer_head16(1.0,1.0)_s0.best.sdict` | 73,652,838 | `2c496ad69036bd58e59a78ec1f42f60c23840c20553f08c8dd8f93b0711f5c57` |
| `chordformer/cache_data/chordformer_head16(1.0,1.0)_s1.best.sdict` | 73,652,838 | `c6072f4237bc64472bb0efc5e6ced5a8e76b15fd5a171d6b250fe88029d6647d` |
| `chordformer/cache_data/chordformer_head16(1.0,1.0)_s2.best.sdict` | 73,652,838 | `239a96e76da24c0d654739d2657e1f8341dd649cb052ce90437b4b22a8ff6e51` |
| `chordformer/cache_data/chordformer_head16(1.0,1.0)_s3.best.sdict` | 73,652,838 | `0e04b933293ad7cb6895c91a63aa6940832adb46a1b895e77afd3d837a24af1b` |
| `chordformer/cache_data/chordformer_head16(1.0,1.0)_s4.best.sdict` | 73,652,838 | `e46e18ff3f2b3f8bef8446b744f4b544d4e6d98cf937ae2b98d42bb22b3da906` |

## 本机验收

- 两个独立环境均在 GPU 0 完成 CUDA 张量运算；ChordFormer 加载五个检查点，ChordMini BTC 和 ChordNet 各加载其检查点。
- 四秒本地合成 WAV 分别通过三个模型的真实推理及 `HarmonyAnalysis` 校验。
- 临时 HTTP 资源库经 `POST /api/assets/{id}/harmony/analyze` 提交三个模型，任务均为 `completed`，可从 `GET /api/assets/{id}/harmony` 读取对应结果；未改动现有歌曲。
- 工作室通过项目启动脚本重启后，本机端口 8930 向前端报告三个模型均为 `ready: true`。
- 对 192.2 秒的现有歌曲伴奏，前端同一 HTTP 接口提交 ChordMini BTC，任务完成并保存 120 个和弦片段；和声与试听音轨接口均返回 HTTP 200。ChordMini ChordNet 对同一音轨的隔离推理完成并生成 130 个片段。
- 保持现有试听 WAV 被 Windows 进程打开时，对同一歌曲再次提交 ChordMini BTC；任务完成，复用原试听音轨且文件大小与修改时间不变。

真实歌曲的和弦识别质量仍需用有标注歌曲与人工听审评估。

## 结构化节拍解码器（2026-09-29）

本机 ChordFormer 环境新增 madmom `0.17.dev0`，固定官方源码提交 `27f032e8947204902c675e5e341a3faf5dc86dae`。Cython 3.0.12 与 Visual Studio C++ Build Tools 完成编译；NumPy 1.24.3、SciPy 1.15.3、PyTorch 2.9.1+cu128 保持原版本。以下命令在已准备的模型环境执行，缺少 `mido` 时先安装 `mido==1.3.3`：

```powershell
uv pip install --python .models/harmony/chordformer/.venv/Scripts/python.exe --no-deps Cython==3.0.12
uv pip install --python .models/harmony/chordformer/.venv/Scripts/python.exe --no-deps --no-build-isolation https://github.com/CPJKU/madmom/archive/27f032e8947204902c675e5e341a3faf5dc86dae.zip
$registryTarget = '.models/harmony/chordformer/.venv/Lib/site-packages/madmom/models'
New-Item -ItemType Directory -Path $registryTarget -Force | Out-Null
foreach ($name in @('__init__.py','LICENSE','README.rst')) {
    Invoke-WebRequest ('https://raw.githubusercontent.com/CPJKU/madmom_models/7e3dc1b0cad499792767074d03c38b194b9b0a79/' + $name) -OutFile (Join-Path $registryTarget $name)
}
.models/harmony/chordformer/.venv/Scripts/python.exe scripts/check_harmony_rhythm.py
```

GitHub 源码 ZIP 未包含 `models` 子模块，需补齐上述官方注册表文件。Beat DBN 只使用拍点概率和 HMM，不加载 madmom 的 RNN 权重。madmom 主代码为 BSD-2-Clause，但子模块注册表本身受 [CC-BY-NC-SA 4.0](https://github.com/CPJKU/madmom_models/blob/7e3dc1b0cad499792767074d03c38b194b9b0a79/LICENSE) 约束；当前用于本机试验，打包分发须保留相应许可。烟测成功才生成 `structure/beat-dbn.json` 就绪记录。

## CREMA 本机资源与调用验证（2026-09-28）

官方公开仓库 [`bmcfee/crema@051c916`](https://github.com/bmcfee/crema/tree/051c91697fd16856a0a1019cc06ee1f11fb52c5f) 位于 `.models/harmony/crema`。仓库中的 `crema/models/chord` 链接到 `training/chords/resources`，以下文件已落盘：

| 文件（相对于 `.models/harmony/crema`） | 字节 | SHA-256 |
| --- | ---: | --- |
| `training/chords/resources/model.h5` | 6,441,860 | `08b80e5b648e743c89284e9bc0b12b993dad1129157a75e0de70e076b0b8a235` |
| `training/chords/resources/model_spec.pkl` | 4,776 | `3769565e5d3f4d3c590a15d92755b8633b0c5fc280c3e76847f875dd5959374c` |
| `training/chords/resources/pump.pkl` | 256,233 | `73034e05996ed1f5979a2bfbd63c5061f074f57a0670e26b8a71808181845ec6` |
| `training/chords/resources/version.txt` | 9 | `b465539b0d547cc7ff40e7120607c2375eb8145d1e661bc180495e02d651f337` |

隔离环境位于 `.models/harmony/crema/.venv-linux`，使用 WSL2 Ubuntu 26.04 和 Python 3.11.15。实际安装版本保存在同目录的 `requirements.lock`。上游源码依赖旧版 `pkg_resources` 和 `keras.models.model_from_config`；验证时使用 `setuptools==80.9.0`、`tf-keras` 启动别名及 `scikit-learn==1.5.2`，没有修改官方源码和权重。仓库 `LICENSE.md` 写 BSD 2-Clause，`setup.cfg` 元数据写 ISC；这些文件目前仅供本机试验。

本机采用 TensorFlow 2.21.0 / tf-keras 2.21.0。worker 在进程启动时补齐隔离环境的 NVIDIA 动态库目录；CPU 初始化官方旧网络后，在 `/GPU:0` 执行完整推理，四个网络输出均在 GPU 上。四秒合成 WAV 的结果与上游 `predict` 一致。192.214785 秒现有歌曲伴奏经实际分析接口生成 97 个片段，保存为独立 CREMA 副本；原四种模型的结果逐一核对保持完整，试听接口返回 HTTP 206。前端点击“重新分析歌曲”→“开始分析”再次完成任务，页面显示 CREMA、97 个片段及可用试听，无错误提示。取消 Windows 任务后，相应 WSL 推理进程已退出。复测命令与就绪标记见[接入执行记录](CREMA_INTEGRATION_PLAN.md)。

# 《珊瑚海》CPU / GPU 男女声分离 benchmark

测试时间：2026-09-17。素材：[BV1DuZFBbEdE](https://www.bilibili.com/video/BV1DuZFBbEdE/)。

选取视频 120–150 秒，提取 44.1 kHz 双声道人声；CPU 和 GPU 读取完全相同的 WAV，各执行三次男女声分离。两条路径使用同一权重、FP32、overlap=8、batch_size=1；每次同时生成男声和女声，输出检查为非空、有限数值。

| 后端 | 三次耗时（秒） | 中位耗时（秒） | RTF |
|---|---|---:|---:|
| CPU | 152.67 / 150.16 / 154.71 | 152.67 | 5.089 |
| CUDA | 21.42 / 20.70 / 20.60 | 20.70 | 0.690 |

**本机男女声分离阶段加速 7.38 倍，耗时下降约 86.4%。** 计时包含分离调用和两条音轨写出，排除下载、前置伴奏／人声分离、模型加载和最终视频封装。模型加载另计：CPU 0.81 秒，GPU 0.80 秒。三次使用同一进程、同一已加载模型；首次调用保留在统计中。

- CPU：Intel Core Ultra 9 290HX Plus，24 核 / 24 线程；PyTorch 线程数 24。
- GPU：NVIDIA GeForce RTX 5070 Laptop GPU，12231 MiB，驱动 610.62。
- 运行时：PyTorch 2.14.0+cu130、CUDA 13.0、audio-separator 0.47.0。
- 权重：`bs_roformer_male_female_by_aufr33_sdr_7.2889.ckpt`。
- 输入 WAV SHA-256：`518ce0230caa791903760601840777f8ae867bebc8b1bb66b00e16f6f9b4bba3`。
- 权重 SHA-256：`3cf11736d1b42a11ae55d8299316585921477dd2a671b24b663660846ca9861b`。

原视频时长 262 秒。本次下载采用未登录时可访问的 852×480 视频及其音频流；视频标题中的 4K／无损描述不是本次下载规格。30 秒片段结果不能直接等同于完整视频总耗时，也不构成分离听感验收。CPU 用 `CUDA_VISIBLE_DEVICES=-1` 隐藏 GPU，并验证模型实际位于 CPU；GPU 验证实际模型参数位于 CUDA。运行时未另外启动构建或其他模型测试。

原始数据：[benchmark.json](benchmark.json)。音频和视频仅保留在本地忽略目录，不随源码或发布包分发。

复现（使用同一来源的本地音频，输出目录需不存在同名中间文件）：

```powershell
.\.venv\Scripts\python.exe scripts\benchmark.py --source audio.m4s --output test-artifacts\benchmark --start 120 --duration 30 --repeats 3
```

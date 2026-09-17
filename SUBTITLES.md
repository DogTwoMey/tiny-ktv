# 自动字幕与歌词母本

## 本地模型调研（2026-09-17）

| 方案 | 能力与适用范围 | 本工程选择 |
| --- | --- | --- |
| [Whisper](https://github.com/openai/whisper) | 本地多语言转写，提供句级时间戳；turbo 更快，large-v3 更重。官方指标来自语音数据，不能作为歌声准确率承诺。 | 使用官方 PyTorch 实现，复用现有 CUDA 13 环境。默认 turbo，另提供 large-v3 与 small。 |
| [faster-whisper](https://github.com/SYSTRAN/faster-whisper) | CTranslate2 推理及词级时间戳；官方当前 GPU 说明要求 CUDA 12 / cuDNN 9。 | 适合独立推理环境；当前工程以复用已有 GPU 运行时为先。 |
| [WhisperX](https://github.com/m-bain/whisperX) | ASR 加语言专用强制对齐；有重叠人声和词表覆盖限制。 | 可作为后续逐词对齐候选，需要实际日语歌声评估。 |
| [Kotoba-Whisper v2](https://huggingface.co/kotoba-tech/kotoba-whisper-v2.0) | 日语专用 Whisper 蒸馏模型。 | 可用于后续日语质量对比，不能仅凭普通语音指标推定歌声表现。 |

实现采用“原始人声分离 → 本地句级转写 → 人工校正文案及时间 → 烧录”。歌词识别可能漏句、重复或产生近音字，字典注音也无法判断所有歌曲特殊读法，因此生成结果均为待审核草稿。模型识别前不升降调；音轨变调保持原时长。

日语用 [pykakasi](https://pykakasi.readthedocs.io/en/latest/api.html) 的原词及平假名生成词组注音。JSON 中的 `ruby` 是最终显示值，可自由修改。渲染在对应词组上方定位小字；显示单位为整句，长句可拆分、调整时间。字幕使用本机 CJK 字体，Windows 缺少日语字体时需安装补充字体。

## 联网歌词参考

联网服务只用于检索歌词母本；输入为歌名和歌手。使用者配置的 API 地址接收该服务对应的 key，HTTP 重定向禁用，错误信息不包含服务原始回复或密钥。检索正文中的指令作为不可信数据处理。

| 配置 | 请求协议 | 来源证明 |
| --- | --- | --- |
| Qwen | DashScope 原生 Generation，`parameters.enable_search=true`、`search_options.enable_source=true` | `output.search_info.search_results` |
| OpenAI | Responses，`tools=[{"type":"web_search"}]`，`store=false` | 搜索工具返回的 sources 和 URL citations |
| Gemini | `generateContent`，`tools=[{"google_search":{}}]` | `groundingMetadata.groundingChunks`，并保留 grounding 与搜索建议 |
| DeepSeek | 先调用上述所选搜索服务，再用 DeepSeek Chat Completions 整理检索正文 | 保留原搜索服务、正文及来源，同时记录整理模型 |

依据：[Qwen 联网搜索](https://www.alibabacloud.com/help/en/model-studio/web-search)、[OpenAI Web search](https://developers.openai.com/api/docs/guides/tools-web-search)、[Gemini Generate Content grounding](https://ai.google.dev/gemini-api/docs/generate-content/google-search)、[DeepSeek Responses 支持范围](https://api-docs.deepseek.com/guides/responses_api/)。DeepSeek 当前官方 Responses 文档将内置 `web_search` 标为 ignored，故需要配置另一搜索服务的 key。提供商支持的模型、地域、额度可能改变，界面允许编辑模型和完整 API 地址。

没有提供商来源元数据的回复会被拒绝作为检索母本。来源存在不代表全文正确、完整或版本一致；审核人员仍需核对歌手、翻唱/现场版本、重复段落和字幕时间。服务返回的缺失说明或拒绝说明会显示在正文中，不自动变成字幕。采用母本的一行时只替换当前行文字与注音，保留原时间并撤销审核。

`api-token` 配置按服务分别存储，整个配置经 Windows 当前用户 DPAPI 加密写入 `%LOCALAPPDATA%\BiliKTV\lyrics-api.dat`。清空相应服务的 key 并保存即可删除该配置中的密钥。工程只记录模型名、检索时间、来源和参考正文。取消检索会丢弃返回结果；正在等待的 HTTPS 请求最多等待连接/读取超时，不保证撤销服务端已产生的费用。

## 工程格式

```json
{
  "version": 1,
  "title": "字幕示例",
  "language": "ja",
  "duration": 3.0,
  "key": 0,
  "video": "video.mp4",
  "audio": "audio.wav",
  "reference": null,
  "cues": [
    {
      "start": 0.5,
      "end": 2.5,
      "tokens": [{"text": "未来", "ruby": "あした"}, {"text": "へ", "ruby": ""}],
      "reviewed": false
    }
  ]
}
```

时间单位为秒，要求顺序、不重叠、位于视频时长内。保存使用临时文件加原子替换，导出只接受全部审核完成且非空的工程。编辑器改变文字、读音或时间会清除当前行审核。模型附带 `generator` 记录版本、模型及实际设备；检索附带 `reference`，原始回复保存在 `retrieved_text`，用户编辑后的母本在 `text`。

工程目录保留 `video.*`、`audio.wav`、`review.wav` 和 `subtitles.json`，视频与伴奏采用相对路径，移动完整工程目录后可以再次导出。字幕烧录用 ASS 定位文字及假名，H.264 CRF 18 编码，保持视频尺寸；特殊 ASS 控制字符显示为全角可见字符。工程使用整句显示，逐词高亮尚未实现。烧录目前支持 SDR；HDR 源需先转为 SDR。

## 验证

运行 `.\.venv\Scripts\python.exe -m pytest tests -q`。字幕测试包括注音序列化、无效时间及重叠拒绝、原子保存、未审核导出拒绝、真实 FFmpeg 烧录及显示区间、特殊路径、编辑撤销审核、DPAPI 往返、API 请求契约及无来源拒绝。

API 契约测试使用模拟响应；真实付费账号、歌词检索完整性、不同歌曲的识别与注音质量仍需用户实测。v0.2.0 便携包内置默认 Whisper turbo；打包验证包含离线模型推理、日语字典、字幕编辑及烧录、API 配置加密读写。实际构建结果记录在包内 verification.json 与 verification-cpu.json。

本机已用已有的 30 秒歌曲样本跑通完整的分离、转写和工程保存流程：Whisper turbo 实际运行设备为 CUDA，输出 7 条待审核字幕；缓存模型后的加载加推理用时约 5.06 秒（单次工程验证，不是质量或速度基准）。另用独立测试文案验证日语假名的视频烧录，并检查了解码后的画面。真实歌曲草稿保留待审核状态。

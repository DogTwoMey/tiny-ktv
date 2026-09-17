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

识别为中文的工程优先使用微软雅黑，缺少时依次使用黑体、宋体；编辑框、预览与视频烧录使用一致的字体选择。日语工程保留日文字体及振假名排版。

字幕列表支持 Ctrl / Shift 多选、“全选”及 Ctrl+A。点击“批量审核通过”，确认所选行的歌词、注音和时间后，会统一标记并保存。修改任意一行仍会撤销该行审核；时间格式无效时不能批量通过。

核对母本的演唱版本并清理正文中的说明后，点击“确认版本并对齐导入”，可一次替换全部识别歌词。母本每个非空文本行生成一条字幕，保留行内空格、标点和重复段落，并重新生成日语注音。请用 Enter 明确分句，文本框随窗口宽度自动折行不算歌词分行。

“确认版本并对齐导入”使用 [Stable-ts 2.19.1](https://github.com/jianfch/stable-ts) 与内置 Whisper turbo 权重，在后台分析原始人声中的演唱位置并计算每句起止。已有工程可点击“模型重新对齐”，保留已编辑的歌词和假名。优先使用工程里的 `vocals.wav`；旧工程会从 `review.wav` 分离人声。上游 Stable-ts 已归档，本工程固定版本并验证 CUDA/CPU 兼容性。

进度与取消按钮位于字幕窗口，对齐期间暂时锁定编辑；取消或失败保留原有工程。成功后保存 `*.before-reference-*.json` 或 `*.before-alignment-*.json` 备份并将全部字幕设为待审核。低置信度或较多文字未定位的句子显示“对齐待核”；无法生成完整有效时间轴时提示改用人工打点。伴唱、重复副歌和拖长音仍需试听核对。

## 字幕工作台

“校时与审核”提供原声波形和播放游标，全曲、30 秒和 10 秒三档范围。点击波形定位，拖动列表选中行的黄色边界调整时间；“选中行起点 / 终点”将点击当刻的音频时间写入列表焦点行。浅蓝色背景标记正在播放的行，“跟随播放行”控制列表自动滚动；播放高亮不会改变编辑选择。多选后可整体提前或延后 0.1 秒；非法时间或重叠会被拒绝。当前行可循环试听。

### 听一遍打点（One play）

点击“听一遍打点”使用当前字幕分句，或在母本页点击“按母本听一遍打点”。播放从歌曲开头开始：

1. 前奏结束、首句开唱时点击“开始此句”（Space）。
2. 每次换句点击“下一句”（Space），同时结束当前句并开始下一句。
3. 遇到间奏点击“结束本句 / 间奏”（G）；下一句开唱时再按 Space，保留句间空档。
4. 误点可“撤销打点 / 回听”（Backspace），从该打点前两秒重新播放；P 暂停或继续。
5. 末句结束按 Space，再点击“应用时间轴”。保存完整备份与待审核字幕；取消保留之前的时间轴。打点中的临时记录仅存在于本次窗口会话。

该窗口显示正在打点的句子和下一句，依据人工推进，不受初始模型时间误差影响。打点完成仍需核对歌词、读音后审核。

将歌词输入光标放到要分开的词组之间，再定位播放游标并“拆分当前行”，可同时拆开文字与时间。游标不在该行内时按文字位置估计拆分时刻。假名组不可从中间拆开；连续多行可合并。过短、长句和偏快提示只用于辅助听审。

“通过并下一条”审核当前行并定位下一条待审行；“下一条待审”可单独跳转。支持最多 50 步会话内撤销/重做。每 15 秒自动保存有效修改到 `subtitles.autosave.json`，不会覆盖正式工程；再次打开可恢复较新草稿。手动保存或确认放弃时清理恢复草稿。

“画面样式”提供整句/匀速扫色、字号、底部距离、高亮色、下一句提示与起唱倒计时。位置预览使用 16:9 示意背景，播放时实时推进；在唱句开始前最多 3 秒显示下一句，倒计时仅出现在句间空档。匀速扫色由句级起止时间驱动，目前按句级边界匀速推进。样式修改无需重新审核歌词。

| 快捷键 | 操作 |
| --- | --- |
| Ctrl+S | 保存 |
| Ctrl+Z / Ctrl+Shift+Z | 撤销 / 重做 |
| Ctrl+空格 | 播放 / 暂停 |
| Ctrl+[ / Ctrl+] | 在播放游标处标记当前行起点 / 终点 |
| Ctrl+Enter | 通过并下一条 |
| Ctrl+A（字幕列表） | 全选 |

“导出字幕文件”支持 ASS、SRT 和 LRC，同样要求全部通过审核。ASS 保留字体、注音、扫色与提示；SRT/LRC 保留主歌词及行级时间，适合其他字幕工具。原始 JSON 工程始终保留完整信息。

## 联网歌词参考

联网服务只用于检索歌词母本；输入为歌名和歌手。使用者配置的 API 地址接收该服务对应的 key，HTTP 重定向禁用，错误信息不包含服务原始回复或密钥。检索正文中的指令作为不可信数据处理。

联网检索与来源链接导入的进度、结果和错误均显示在字幕工作台，可在“歌词母本”页取消检索。关闭字幕窗口会取消尚未完成的检索；检索期间重复操作会禁用。

中文歌名先尝试萌娘百科同名词条，仅提取“歌词”段落中的歌词块；词条标题不匹配、没有歌词或页面不可读取时再调用配置的模型。百科请求只发送词条地址，不携带 API key。也可点击“从萌娘百科链接导入歌词”输入具体词条地址。百科内容仍是待人工核对的候选，需确认演唱版本，不能因同名便直接认定与视频一致。

Qwen 的检索条件与整理指令分别发送，并开启强制搜索。返回结果区分取得歌词、仅找到页面、未找到以及未确认格式；缺失说明和未确认的模型回复不能直接采用为字幕。来源网站无法读取时，可在浏览器中核对后通过 TXT 导入。

| 配置 | 请求协议 | 来源证明 |
| --- | --- | --- |
| Qwen | DashScope 原生 Generation / MultiModalConversation，`parameters.enable_search=true`、`search_options.enable_source=true` | `output.search_info.search_results` |
| OpenAI | Responses，`tools=[{"type":"web_search"}]`，`store=false` | 搜索工具返回的 sources 和 URL citations |
| Gemini | `generateContent`，`tools=[{"google_search":{}}]` | `groundingMetadata.groundingChunks`，并保留 grounding 与搜索建议 |
| DeepSeek | 先调用上述所选搜索服务，再用 DeepSeek Chat Completions 整理检索正文 | 保留原搜索服务、正文及来源，同时记录整理模型 |

依据：[Qwen 联网搜索](https://www.alibabacloud.com/help/en/model-studio/web-search)、[OpenAI Web search](https://developers.openai.com/api/docs/guides/tools-web-search)、[Gemini Generate Content grounding](https://ai.google.dev/gemini-api/docs/generate-content/google-search)、[DeepSeek Responses 支持范围](https://api-docs.deepseek.com/guides/responses_api/)。DeepSeek 当前官方 Responses 文档将内置 `web_search` 标为 ignored，故需要配置另一搜索服务的 key。提供商支持的模型、地域、额度可能改变，界面允许编辑模型和完整 API 地址。

没有提供商来源元数据的回复会被拒绝作为检索母本。来源存在不代表全文正确、完整或版本一致；审核人员仍需核对歌手、翻唱/现场版本、重复段落和字幕时间。服务返回的缺失说明或拒绝说明会显示在正文中，不自动变成字幕。采用母本的一行时只替换当前行文字与注音，保留原时间并撤销审核。

`api-token` 配置按服务分别存储，整个配置经 Windows 当前用户 DPAPI 加密。源码运行时保存到工程内 `.local/lyrics-api.dat`（已加入 `.gitignore`）；本地文件不存在时可读取 `%LOCALAPPDATA%\BiliKTV\lyrics-api.dat` 中的已有配置。便携包继续在该用户目录读写。清空相应服务的 key 并保存即可删除该配置中的密钥。字幕工程只记录模型名、检索时间、来源和参考正文。取消检索会丢弃返回结果；正在等待的 HTTPS 请求最多等待连接/读取超时，不保证撤销服务端已产生的费用。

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

对齐附带工程级 `alignment` 记录方法、模型和实际设备；每句的可选 `alignment` 记录置信度与待核标记。人工改变该句文字或时间后清除该句模型标记。One play 完成后记录 `alignment.method = "one-play"`。这些字段不改变 version=1 的媒体与时间校验规则。

可选 `subtitle_style` 保存显示选项，例如 `{"mode":"sweep","font_size":48,"color":"#FFD54F","bottom":110,"next_line":true,"countdown":true}`。旧 version=1 工程缺少该字段时沿用整句显示。字号和底距采用 1280×720 排版基准，输出按视频尺寸缩放。

工程目录保留 `video.*`、`audio.wav`、`review.wav`、新工程的 `vocals.wav` 和 `subtitles.json`，视频与伴奏采用相对路径，移动完整工程目录后可以再次导出。字幕烧录用 ASS 定位文字及假名，H.264 CRF 18 编码，保持视频尺寸；特殊 ASS 控制字符显示为全角可见字符。烧录目前支持 SDR；HDR 源需先转为 SDR。

## 验证

运行 `.\.venv\Scripts\python.exe -m pytest tests -q`。字幕测试包括注音序列化、无效时间及重叠拒绝、原子保存、未审核导出拒绝、真实 FFmpeg 烧录及扫色画面、特殊路径、Windows 原声定位与暂停、撤销/重做、草稿恢复、整首替换、连续与批量审核、DPAPI 往返、API 请求契约及无来源拒绝。

API 契约测试使用模拟响应；真实付费账号、歌词检索完整性、不同歌曲的识别与注音质量仍需用户实测。v0.2.0 便携包内置默认 Whisper turbo；打包验证包含离线模型推理、日语字典、字幕编辑及烧录、API 配置加密读写。实际构建结果记录在包内 verification.json 与 verification-cpu.json。

本机已用已有的 30 秒歌曲样本跑通完整的分离、转写和工程保存流程：Whisper turbo 实际运行设备为 CUDA，输出 7 条待审核字幕；缓存模型后的加载加推理用时约 5.06 秒（单次工程验证，不是质量或速度基准）。另用独立测试文案验证日语假名的视频烧录，并检查了解码后的画面。真实歌曲草稿保留待审核状态。

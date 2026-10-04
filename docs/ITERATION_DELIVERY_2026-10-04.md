# 任务准备与导出验证迭代

日期：2026-10-04。实施入口：[下一阶段实施计划](IMPLEMENTATION_PLAN_2026-10-04.md)。源码环境为 Windows，基线 HEAD 为 `65a108a1b427c8062166e6b153a2f2828da3aed0`，实际验证对象包含当前工作树中已有的未提交修改。

## 本轮交付

任务提交前读取 `/api/capabilities.operations`，按所选任务与模型汇总缺项。创建资源、混音分离与试听、制作导出、显式歌词对齐及和声分析共用这一准备入口。缺项时在当前页面打开准备弹窗，定位对应模型；返回时当前页面仍挂载，保留歌曲、参数、草稿和播放状态。准备完毕后由用户再次触发原动作。

能力接口复用现有模型、依赖及媒体环境状态；执行侧的 AI 依赖校验共用必要判断。查询不会创建媒体任务或下载权重；模型准备仍由已有显式按钮触发。`available` 为 true、false 或 null，旧响应及尚未确认的状态继续由提交侧检查。工程 revision、素材和磁盘等即时条件由服务端执行入口校验。

制作页区分“下载本次输出”与“下载最近输出”。导出检查工具使用显式 JSON 清单，只读指定文件，记录完整音频解码、样本时长、峰值、视频完整解码、ZIP CRC 与清单引用、文件 SHA256、检查参数及工具版本。报告中的工程版本、源摘要和配方来自输入清单，用于追溯该批次。

| 工作包 | 当前证据 | 后续验收 |
| --- | --- | --- |
| A0 | HEAD、初始工作树状态和文件摘要已保存；浏览器使用独立数据目录与 CC0 合成示例 | 长歌词、多角色、变拍及真实分析素材加入后继续扩展样例 |
| A1 | 源码与自动化通过；缺 AI 环境时歌词对齐、混音分离的定位与返回已在浏览器验证 | 实际组件安装、文件校验完成后再次执行模型任务；准备失败与环境变化的完整浏览器流程 |
| A2 | 歌词草稿保护、混音准备返回、导出进行中与完成反馈，以及四种视口已验证 | 同歌前进后退、全部任务竞态及断连恢复、200% 缩放、主题、减少动画、完整键盘与读屏验收 |
| A3 | 检查工具与故障回归通过；四种实际合成导出全部通过，失败清单退出码为 1 | 有使用权的真实批次和同摘要听审，检查角色串音、削波与歌词同步 |
| A4 / Q01 / R05 / A5 | 保持计划中的依赖与验收条件 | 目标实体设备、人工参考集和最终分发包分别准备后推进 |

## 自动化验证

提交版本基于上述 HEAD，叠加本轮 16 个路径的独立改动，并在隔离副本中另行验证：后端 `500 passed, 5 skipped, 2 warnings`；前端 83 项测试及生产构建通过。五项跳过分别为桥接尚未在隔离目录构建、两个和声模型环境测试、两个 Windows 符号链接权限测试。

以下结果对应包含原有修改的工作树，保留为本轮开发与浏览器验收的实际运行基线：

- 后端完整回归：`535 passed, 4 skipped, 2 warnings`。跳过项为两个和声模型环境测试及两个 Windows 符号链接权限测试；警告来自 Starlette / HTTPX 与 AnyIO 的弃用提示。
- 最终导出工具、能力派生与 HTTP 接口定向回归：20 项通过。
- 前端：18 个文件、92 项测试通过；TypeScript 检查与 Vite 生产构建通过。
- `git diff --check` 通过。范围外的原有修改按初始摘要核对；模型权重、用户运行数据和配置保留原状。

最终工具补充 FFmpeg 版本、ZIP CRC 故障用例后，重新运行了对应定向回归。以上是源码环境结果；模型质量、现场播放及最终安装包各自保留验收入口。

## 浏览器复现记录

浏览器为 Codex In-app Browser，页面运行于本机独立测试服务，数据目录为 `.work/iteration-20261004/studio`。示例原曲长 16 秒、4 行歌词。通过测试服务将 AI 依赖固定为缺失，不执行模型下载或推理。

| 操作 | 实际结果 |
| --- | --- |
| 编辑第一句且尚未应用 → 音频对齐 | 弹窗显示组件和模型文件缺项，歌词识别区域优先显示 Whisper Turbo |
| 返回原任务 | 仍为同歌歌词页，未应用的文本保持原值 |
| 有歌词草稿 → 点击混音 → 继续编辑 | 保持原歌词页与文本；导航未继续执行 |
| 应用并保存歌词 → 打开混音 | 新歌词在播放器显示，继续使用同一工程 |
| 速度改为 1.25 → 重新分离 → 返回 | 伴奏 / 人声分离准备区域优先显示；速度仍为 1.25，配方草稿保留 |
| 保存并导出 WAV | 进行中显示实际任务阶段；完成后显示“下载本次输出” |

歌词页与混音页都检查了下列实际 CSS 视口，页面 `scrollWidth` 等于 `clientWidth`，整页未出现横向溢出。

| `innerWidth` | `clientWidth` | `scrollWidth` |
| --- | --- | --- |
| 375 | 360 | 360 |
| 768 | 753 | 753 |
| 1024 | 1009 | 1009 |
| 1440 | 1425 | 1425 |

本机证据保存在 `.work/iteration-20261004/viewport-results.json` 及 `screenshots/preparation.png`、`screenshots/preparation-mix.png`。视口覆盖仅说明上述页面与样例；完整 A2 矩阵继续按计划执行。

## 导出检查用法与结果

清单为 version 1，文件路径相对清单所在目录，且必须位于该目录内。媒体格式支持 `video`（MP4）、`audio`（WAV）；归档支持 `project`、`stems`（ZIP）。媒体项必须显式给出原曲时长和是否预期有声；倍率默认 1。

```json
{
  "version": 1,
  "exports": [
    {"file": "song.mp4", "format": "video", "original_seconds": 16, "tempo": 1.25, "has_sound": true},
    {"file": "song.wav", "format": "audio", "original_seconds": 16, "tempo": 1.25, "has_sound": true},
    {"file": "project.zip", "format": "project"},
    {"file": "stems.zip", "format": "stems"}
  ]
}
```

```powershell
.\.venv\Scripts\python.exe scripts/verify_exports.py path/to/manifest.json --output path/to/report.json
```

全部通过返回 0，文件检查失败返回 1。输出报告使用新文件名，避免覆盖已有报告。默认时长容差为 `max(0.15 秒, 预期时长 × 0.1%)`，有声峰值下限为 `0.00001`；可通过清单的 `checks.duration_tolerance_seconds`、`duration_tolerance_ratio`、`peak_floor` 显式调整。

本轮通过 HTTP 实际导出并下载四种格式。WAV / MP4 的预期时长为 `16 / 1.25 = 12.8` 秒，音频峰值非零；两个 ZIP 的 CRC 和引用完整。实际报告为 `.work/iteration-20261004/exports-report-final.json`：总数 4、通过 4、无失败。工具版本：Python 3.12.13、PyAV 18.1.0、NumPy 2.5.3、FFmpeg 7.1。

错误时长清单的实际 CLI 退出码为 1，报告为 `.work/iteration-20261004/exports-failure-report.json`。回归还覆盖截断视频、预期有声却静音、有意静音、越界文件、ZIP CRC 损坏、缺失引用和归档类型不符。

## 变更范围与恢复

本轮修改 `biliktv/model_registry.py`、`server.py`、`studio.py`，以及前端 `App.tsx`、`Editor.tsx`、`Production.tsx`、`Harmony.tsx`、`RuntimePanel.tsx`；新增 `capabilities.ts`、`scripts/verify_exports.py` 及对应回归。计划状态同步到本轮证据。

本轮按独立变更范围提交。初始快照、文件摘要和补丁保存在 `.work/iteration-20261004`。恢复应按本轮补丁逐文件撤回；与原有修改重叠的文件先对照快照及摘要，保留原有工作树内容。

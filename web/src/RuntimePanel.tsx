import { useEffect, useRef, useState } from "react";
import { Alert, Button, Chip, LinearProgress, MenuItem, Stack, TextField, Typography } from "@mui/material";
import { api, post } from "./api";

interface Model {
  id: string;
  label: string;
  description: string;
  source: string;
  installed: boolean | null;
  bytes: number;
  expected_bytes: number;
  completed_bytes: number;
  partial_bytes: number;
  status: string;
  stage: string;
  error?: string;
  group?: string;
  order?: number;
  capabilities?: string[];
  runtime_status: string;
  runtime_ready?: boolean;
  quality_status?: string;
  license_review?: { code: { identifier: string | null; source_url?: string | null }; weights: { identifier: string | null; source_url?: string | null } };
  source_url?: string | null;
  execution_mode?: string;
  payment_required?: boolean | null;
  offline_tested?: boolean | null;
  selection_role?: string | null;
  components?: { id: string; label: string; code_license: string | null; weights_license: string | null; source_url: string }[];
  validation_status?: string;
  license?: string;
  limitations?: string;
  download_available: boolean;
  download_unavailable?: string;
}
interface Capabilities {
  models: Model[];
  model_bytes: number;
  active: string | null;
  dependencies: Record<string, boolean>;
}
interface Candidate {
  id: string;
  label: string;
  description: string;
  url: string;
  caveat?: string;
}
interface ModelGroup {
  id: string;
  label: string;
  models: string[];
  candidates: string[];
  defaultModel?: string;
  current?: { id: string; label: string; description: string };
}
const labels: Record<string, string> = {
  waiting: "等待文件可用", downloading: "正在下载", verifying: "正在校验",
  cancelling: "正在取消", ready: "已校验", cached: "已缓存，待校验",
  missing: "尚未下载", cancelled: "已暂停", failed: "准备失败",
  unavailable: "下载待准备", external: "独立准备的文件", builtin: "内置算法",
};
const size = (bytes: number) => bytes >= 1024 ** 3
  ? `${(bytes / 1024 ** 3).toFixed(2)} GiB` : `${(bytes / 1024 ** 2).toFixed(1)} MiB`;
const groups: ModelGroup[] = [
  { id: "vocal", label: "伴奏 / 人声分离", models: ["vocal"], candidates: ["mel-band-roformer"] },
  { id: "gender", label: "男声 / 女声分离", models: ["gender"], candidates: [] },
  { id: "voice-extraction", label: "参考声线提取", models: [], candidates: [], defaultModel: "wesep-ecapa" },
  { id: "voice-separation", label: "多声线分离", models: [], candidates: [], defaultModel: "unmixx" },
  { id: "voice-matching", label: "声纹匹配", models: [], candidates: [] },
  { id: "lyrics", label: "歌词识别", models: ["small", "turbo", "large-v3"], candidates: ["qwen3-asr-0.6b", "qwen3-asr-1.7b", "sensevoice-small", "distil-whisper-large-v3"] },
  { id: "alignment", label: "歌词字词对齐", models: [], current: { id: "stable-ts-alignment", label: "stable-ts · Whisper 注意力对齐", description: "当前使用所选 Whisper 权重对已有歌词进行对齐" }, candidates: ["qwen3-forced-aligner-0.6b"] },
  { id: "engine", label: "歌词识别推理引擎", models: [], current: { id: "stable-ts-engine", label: "stable-ts · Whisper", description: "当前本地歌词识别的推理引擎" }, candidates: ["faster-whisper", "whisper-cpp"] },
  { id: "kana", label: "日语假名声学校验", models: ["kana"], candidates: [] },
  { id: "stems", label: "多乐器分轨", models: [], candidates: ["demucs-v4"] },
  { id: "melody", label: "旋律 / MIDI", models: [], candidates: ["basic-pitch"] },
  { id: "pitch", label: "练唱音高轨迹", models: [], candidates: [] },
  { id: "harmony", label: "和声 / 节拍 / 旋律分析", models: [], candidates: [] },
];
const specifications: Record<string, string> = {
  vocal: "UVR MDX · Inst HQ 3", gender: "BS-Roformer · 男女人声",
  small: "Whisper Small · 轻量", turbo: "Whisper Turbo · 均衡",
  "large-v3": "Whisper Large v3 · 精度优先", kana: "Wav2Vec2 · 日语假名",
};
const candidates: Candidate[] = [
  { id: "qwen3-asr-0.6b", label: "Qwen3-ASR 0.6B", description: "歌声与多语歌词识别候选", url: "https://github.com/QwenLM/Qwen3-ASR" },
  { id: "qwen3-asr-1.7b", label: "Qwen3-ASR 1.7B", description: "歌声与多语歌词识别候选", url: "https://github.com/QwenLM/Qwen3-ASR" },
  { id: "qwen3-forced-aligner-0.6b", label: "Qwen3-ForcedAligner 0.6B", description: "已有歌词的字词时间对齐候选", url: "https://huggingface.co/Qwen/Qwen3-ForcedAligner-0.6B" },
  { id: "faster-whisper", label: "faster-whisper", description: "Whisper 加速推理引擎候选", url: "https://github.com/SYSTRAN/faster-whisper" },
  { id: "whisper-cpp", label: "whisper.cpp", description: "Mac / 端侧量化推理引擎候选", url: "https://github.com/ggml-org/whisper.cpp" },
  { id: "mel-band-roformer", label: "Mel-Band RoFormer", description: "伴奏与人声分离候选", url: "https://huggingface.co/KimberleyJSN/melbandroformer" },
  { id: "demucs-v4", label: "Demucs v4", description: "鼓、贝司、其他乐器分轨候选", url: "https://github.com/facebookresearch/demucs", caveat: "权重用途待核" },
  { id: "sensevoice-small", label: "SenseVoiceSmall", description: "轻量中日韩歌词识别候选", url: "https://huggingface.co/FunAudioLLM/SenseVoiceSmall", caveat: "权重条款待核" },
  { id: "distil-whisper-large-v3", label: "Distil-Whisper large-v3", description: "英文歌词识别候选", url: "https://huggingface.co/distil-whisper/distil-large-v3", caveat: "仅英语" },
  { id: "basic-pitch", label: "Basic Pitch", description: "单独声部的旋律 / MIDI 音符提取候选", url: "https://github.com/spotify/basic-pitch" },
];

export default function RuntimePanel({ preferredModel = "turbo", focusModel }: { preferredModel?: string; focusModel?: string }) {
  const [data, setData] = useState<Capabilities>();
  const [selection, setSelection] = useState<Record<string, string>>({ lyrics: preferredModel });
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const appliedFocus = useRef<string | undefined>(undefined);
  useEffect(() => {
    if (!focusModel) { appliedFocus.current = undefined; return; }
    if (appliedFocus.current === focusModel || !data) return;
    const group = groups.find(group => group.models.includes(focusModel) || data.models.some(model => model.id === focusModel && model.group === group.id));
    if (group) { setSelection(current => ({ ...current, [group.id]: focusModel })); appliedFocus.current = focusModel; }
  }, [focusModel, data?.models]);
  useEffect(() => {
    setSelection((current) => ({ ...current, lyrics: preferredModel }));
  }, [preferredModel]);
  const load = async () => {
    setData(await api<Capabilities>("/capabilities"));
  };
  useEffect(() => {
    let stopped = false;
    let timer: ReturnType<typeof setTimeout>;
    const poll = async () => {
      try {
        const result = await api<Capabilities>("/capabilities");
        if (!stopped) { setData(result); setError(""); }
      } catch (cause) {
        if (!stopped) setError((cause as Error).message);
      } finally {
        if (!stopped) timer = setTimeout(() => void poll(), 2000);
      }
    };
    void poll();
    return () => { stopped = true; clearTimeout(timer); };
  }, []);
  const action = async (model?: Model, cancel = false) => {
    setBusy(true);
    setError("");
    try {
      if (model) {
        const path = `/models/${encodeURIComponent(model.id)}/download`;
        if (cancel) await api(path, { method: "DELETE" });
        else await post(path);
      }
      await load();
    } catch (cause) { setError((cause as Error).message); }
    finally { setBusy(false); }
  };
  return <section className="panel settings-panel full-width">
    <div className="section-heading">
      <div>
        <Typography variant="h6">本地模型</Typography>
        <Typography variant="body2" color="text.secondary">按能力下载和校验模型文件；每个模型单独显示 Web 推理接入与实验验证状态。</Typography>
      </div>
      <Button sx={{ flexShrink: 0, whiteSpace: "nowrap" }} disabled={busy} onClick={() => void action()}>刷新状态</Button>
    </div>
    {data && <>
      <Stack direction="row" sx={{ gap: 1, flexWrap: "wrap", mb: 2 }}>
        <Chip label={`已缓存 ${size(data.model_bytes)}`} variant="outlined" />
        <Chip label={Object.values(data.dependencies).every(Boolean) ? "基础 AI 依赖已安装" : "核心媒体环境"} variant="outlined" />
        <Chip label="CUDA 可用时优先 GPU" variant="outlined" />
      </Stack>
      <div className="model-list">{[
        { id: "voices", label: "人声与声部", groups: ["vocal", "gender", "voice-extraction", "voice-separation", "voice-matching", "stems"] },
        { id: "lyrics", label: "歌词与字幕", groups: ["lyrics", "alignment", "engine", "kana"] },
        { id: "music", label: "和声与练唱", groups: ["harmony", "melody", "pitch"] },
      ].map(parent => {
        const members = groups.filter(group => parent.groups.includes(group.id));
        const models = data.models.filter(model => members.some(group => group.models.includes(model.id) || model.group === group.id));
        const focused = !!focusModel && models.some(model => model.id === focusModel);
        const active = models.some(model => model.id === data.active);
        return <details className="model-parent" key={`${parent.id}:${focusModel || ""}`} open={focused || active || undefined}>
          <summary><span>{parent.label}</span><span>{models.length} 个模型 · {models.filter(model => model.installed || model.runtime_ready).length} 个已准备{active ? " · 正在处理" : ""}{models.some(model => model.status === "failed") ? " · 有准备失败" : ""}</span></summary>
          {members.map((group) => {
        const options = data.models.filter((model) => group.models.includes(model.id) || model.group === group.id).sort((a, b) => (a.order ?? 0) - (b.order ?? 0));
        const candidateOptions = group.candidates.flatMap((id) => candidates.filter((candidate) => candidate.id === id));
        const active = options.find((model) => model.status === "running" || model.id === data.active);
        const requested = selection[group.id] || (options.some(option => option.id === focusModel) ? focusModel : undefined) || group.defaultModel;
        const selectedId = active?.id || [...options, ...candidateOptions, ...(group.current ? [group.current] : [])].find((option) => option.id === requested)?.id || options[0]?.id || group.current?.id || candidateOptions[0]?.id;
        const model = options.find((option) => option.id === selectedId);
        const candidate = candidateOptions.find((option) => option.id === selectedId);
        const current = group.current?.id === selectedId ? group.current : undefined;
        if (!model && !candidate && !current) return null;
        const status = model?.status || (model?.installed ? "cached" : "missing");
        const running = !!model && status === "running";
        const progress = model && model.expected_bytes > 0 ? Math.min(100, 100 * model.completed_bytes / model.expected_bytes) : 0;
        const focused = !!focusModel && model?.id === focusModel;
        return <details className="model-child" key={`${group.id}:${focusModel || ""}`} open={focused || running || undefined}>
          <summary><span>{group.label}</span><span>{model ? `${specifications[model.id] || model.label} · ${labels[running ? model.stage : status] || status}` : candidate?.label || current?.label}</span></summary>
          <div className="model-download-row">
          <div>
            <Typography variant="subtitle2">{group.label}</Typography>
            <Typography variant="body2" color="text.secondary">{model?.description || candidate?.description || current?.description}</Typography>
            {model ? <Typography variant="caption" color="text.secondary">{model.source ? `${model.source} · ` : ""}{["external", "builtin"].includes(model.status) ? "独立准备 / 内置算法" : size(model.expected_bytes)}
              {model.partial_bytes > 0 && !running ? ` · 可续传 ${size(model.partial_bytes)}` : ""}</Typography>
              : candidate ? <Typography variant="caption" color="text.secondary">调研候选 · 尚未接入本机推理</Typography>
                : <Typography variant="caption" color="text.secondary">当前本地流程</Typography>}
            {model?.license_review && <Typography variant="caption" color="text.secondary" sx={{ display: "block" }}>
              代码许可：{model.license_review.code.source_url ? <a href={model.license_review.code.source_url} target="_blank" rel="noreferrer">{model.license_review.code.identifier || "待核验"}</a> : model.license_review.code.identifier || "待核验"}
              {" · "}权重许可：{model.license_review.weights.source_url ? <a href={model.license_review.weights.source_url} target="_blank" rel="noreferrer">{model.license_review.weights.identifier || "待核验"}</a> : model.license_review.weights.identifier || "待核验"}
            </Typography>}
            {model?.components?.map((component) => <Typography key={component.id} variant="caption" color="text.secondary" sx={{ display: "block" }}>
              <a href={component.source_url} target="_blank" rel="noreferrer">{component.label}</a>：代码 {component.code_license || "待核验"} · 权重 {component.weights_license || "待核验"}
            </Typography>)}
            {model?.execution_mode && <Typography variant="caption" color="text.secondary" sx={{ display: "block" }}>
              {model.execution_mode === "local" ? "本地执行" : model.execution_mode === "cloud" ? "云端执行" : "执行方式待核验"}
              {" · "}{model.payment_required == null ? "费用待核验" : model.payment_required ? "需要付费" : "无强制模型 / API 费用"}
              {" · "}{model.offline_tested === true ? "断网已验收" : "断网待验收"}
            </Typography>}
            {model?.license && <Typography variant="caption" color="text.secondary" sx={{ display: "block" }}>登记许可说明：{model.license}</Typography>}
            {model?.limitations && <Typography variant="body2" color="text.secondary">{model.limitations}</Typography>}
            {model?.download_unavailable && <Typography variant="body2" color="text.secondary">{model.download_unavailable}</Typography>}
          </div>
          {options.length + candidateOptions.length + (group.current ? 1 : 0) > 1 || candidate ? <TextField select size="small" label={group.id === "engine" ? "推理引擎" : "模型规格"} value={selectedId}
            disabled={busy || !!active}
            slotProps={{ select: {
              inputProps: { "aria-label": `${group.label}模型规格` },
              renderValue: (value) => {
                const id = String(value);
                const runtime = options.find((option) => option.id === id);
                return candidateOptions.find((option) => option.id === id)?.label
                  || (runtime ? `${specifications[id] || runtime.label}${id === group.defaultModel ? " · 默认" : ""}${runtime.installed ? " · 已缓存" : ""}` : group.current?.label || "");
              },
            } }}
            onChange={(event) => setSelection((current) => ({ ...current, [group.id]: event.target.value }))}>
            {options.map((option) => <MenuItem key={option.id} value={option.id}>
              {specifications[option.id] || option.label}{option.id === group.defaultModel ? " · 默认" : ""}{option.installed ? " · 已缓存" : ""}
            </MenuItem>)}
            {group.current && <MenuItem value={group.current.id}>{group.current.label}</MenuItem>}
            {candidateOptions.map((option) => <MenuItem key={option.id} value={option.id} className="model-candidate-option">
              <span>{option.label}</span><Chip size="small" label="实验" variant="outlined" /><Chip size="small" label="未评测" variant="outlined" />
            </MenuItem>)}
          </TextField> : <Typography variant="body2" color="text.secondary">{specifications[model!.id] || model!.label}</Typography>}
          {model ? <Stack direction="row" sx={{ alignItems: "center", gap: 1, flexWrap: "wrap" }}>
            <Chip size="small" label={model.runtime_status === "integrated" ? "Web 已接入" : "Web 推理待接入"} variant="outlined" />
            {model.runtime_ready !== undefined && <Chip size="small" label={model.runtime_ready ? "环境已准备" : "环境待准备"} variant="outlined" />}
            {model.validation_status && <Chip size="small" label={model.validation_status === "experimental" ? "有本地实验记录" : "模型待验证"} variant="outlined" />}
            {model.quality_status && <Chip size="small" label={model.quality_status === "accepted" ? "质量已验收" : "质量待验收"} variant="outlined" />}
            {model.selection_role === "license_review_baseline_candidate" && <Chip size="small" label="许可审查基线候选" variant="outlined" />}
            <Chip size="small" label={labels[running ? model.stage : status] || status}
              color={status === "ready" ? "secondary" : "default"} variant="outlined" />
            {running ? <Button disabled={busy || model.stage === "cancelling"} onClick={() => void action(model, true)} aria-label={`取消${model.label}下载`}>取消</Button>
              : !["external", "builtin"].includes(model.status) && <Button variant="outlined" disabled={busy || !!data.active || model.download_available === false} onClick={() => void action(model)} aria-label={`准备${model.label}`}>
                {status === "failed" ? "重试" : model.partial_bytes ? "继续下载" : model.installed ? "校验文件" : "下载模型"}
              </Button>}
          </Stack> : candidate ? <Stack direction="row" sx={{ alignItems: "center", gap: 1, flexWrap: "wrap" }}>
            <Chip size="small" label="实验" variant="outlined" />
            <Chip size="small" label="未评测" variant="outlined" />
            <Chip size="small" label="未接入" variant="outlined" />
            {candidate?.caveat && <Chip size="small" label={candidate.caveat} variant="outlined" />}
            <Button component="a" href={candidate?.url} target="_blank" rel="noreferrer">查看资料</Button>
          </Stack> : <Stack direction="row" sx={{ alignItems: "center", gap: 1, flexWrap: "wrap" }}>
            <Chip size="small" label="当前使用" variant="outlined" />
          </Stack>}
          {model && running && <div className="model-download-progress" aria-live="polite">
            <LinearProgress aria-label={`${model.label}下载进度`} variant={model.stage === "downloading" ? "determinate" : "indeterminate"} value={progress} />
            <Typography variant="caption" color="text.secondary">{size(model.completed_bytes)} / {["external", "builtin"].includes(model.status) ? "独立准备 / 内置算法" : size(model.expected_bytes)} · {labels[model.stage]}</Typography>
          </div>}
          {model?.error && model.status === "failed" && <Alert className="model-download-progress" severity="warning">{model.error}</Alert>}
        </div></details>;
      })}</details>;
      })}</div>
      <Typography variant="body2" color="text.secondary" sx={{ mt: 2 }}>模型按需下载并校验，取消后保留下载进度。男女人声包包含基础分离模型，已有文件会复用。核心安装也能提前准备模型；自动分离、识别和对齐需要在主机运行 install-ai 安装推理组件。</Typography>
      <Typography variant="body2" color="text.secondary" sx={{ mt: 1 }}>声线研究模型的下载管理已接入；文件校验、运行环境与质量验收分别记录。实验记录表示完成过本地试验，角色分离质量仍需验收。声纹匹配用于识别角色。</Typography>
      <Typography variant="body2" color="text.secondary" sx={{ mt: 1 }}>和声模型复用和声分析页的准备状态；结构化和声使用 Beat This!、CREPE 与 ChordFormer。环境可运行后，仍需按歌曲标注验收准确率与断网运行。</Typography>
      <Typography variant="body2" color="text.secondary" sx={{ mt: 1 }}>离线迁移可使用主机的模型打包与导入命令，详见随包说明中的“模型下载与离线包”。</Typography>
    </>}
    {error && <Alert severity="warning">{error}</Alert>}
  </section>;
}

import { useEffect, useRef, useState } from "react";
import { Alert, Button, Checkbox, Chip, CircularProgress, FormControlLabel, MenuItem, Slider, Stack, TextField, Typography } from "@mui/material";
import { api, downloadUrl, mediaUrl, post } from "./api";
import type { Asset, Job, Project, Settings, StudioState } from "./types";
import Player from "./Player";
import DraftRecovery from "./DraftRecovery";
import type { Preflight } from "./capabilities";
import { draftKey, draftMatches, readLocal, songContext, writeLocal, type EditActions, type LocalDraft } from "./workspace";

interface Mix {
  key: number; tempo: number; gains: Record<string, number>; sample_rate: 44100 | 48000;
  singer_gains?: Record<string, number>; singer_solo?: string[];
  quality: "standard" | "rubberband"; bpm: number | null; beats_per_bar: number;
  beat_offset: number; click_source?: "fixed" | "structure"; markers: { time: number; label: string }[]; click: boolean;
}
interface ProductionInfo {
  stems: { id: string; label: string; available: boolean }[];
  mix_defaults: Mix; quality: { rubberband: boolean }; can_separate: boolean;
  inference?: { device: string; stages?: { model: string; backend: string }[] };
}
interface Props { asset: Asset; settings: Settings; onJob: (job: Job) => void; onDirty: (dirty: boolean) => void; onBack: () => void; jobs: Job[]; onActions?: (actions: EditActions) => void; preflight?: Preflight }
type PreparedPreset = { ids: string[]; label: string; version: number };

export default function Production({ asset, settings, onJob, onDirty, onBack, jobs, onActions, preflight }: Props) {
  const [project, setProject] = useState<Project>();
  const [info, setInfo] = useState<ProductionInfo>();
  const [mix, setMix] = useState<Mix>();
  const [markers, setMarkers] = useState("");
  const [time, setTime] = useState(songContext(asset.id).time);
  const [exportJob, setExportJob] = useState("");
  const [recovery, setRecovery] = useState<LocalDraft<{ mix: Mix; markers: string; format: string; burn: boolean }>>();
  const [draftStored, setDraftStored] = useState(false);
  const running = useRef(false), saving = useRef(false);
  const localKey = draftKey(asset.id, "mix");
  const activeJob = jobs.find(job => (job.project_id || job.source_asset_id || job.asset_id) === asset.id && ["queued", "running"].includes(job.status));
  const outputJob = jobs.find(job => job.id === exportJob) || jobs.find(job => job.source_asset_id === asset.id && job.operation === "produce" && job.status === "completed");
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const outputPreferences = useRef(readLocal<{ format: string; burn: boolean }>(`biliktv-output:${asset.id}`));
  const [format, setFormat] = useState(outputPreferences.current?.format || "video");
  const [burn, setBurn] = useState(outputPreferences.current?.burn ?? true);
  useEffect(() => { writeLocal(`biliktv-output:${asset.id}`, { format, burn }); }, [format, burn, asset.id]);
  const [mode, setMode] = useState("all");
  const [quality, setQuality] = useState("standard");
  const [modelId, setModelId] = useState("vocal");
  const [stemName, setStemName] = useState("harmony");
  const [previewJob, setPreviewJob] = useState("");
  const [previewAsset, setPreviewAsset] = useState("");
  const [mixResetKey, setMixResetKey] = useState(0);
  const file = useRef<HTMLInputElement>(null);
  const dirty = useRef(false);
  const loadGeneration = useRef(0);
  const mixVersion = useRef(0);
  const pendingPreset = useRef<(PreparedPreset & { jobId: string }) | undefined>(undefined);
  const [readyPreset, setReadyPreset] = useState<PreparedPreset>();
  const previewVersion = useRef(0);
  const markDirty = (value: boolean) => {
    dirty.current = value; onDirty(value);
    if (value) { mixVersion.current++; setPreviewAsset(""); }
  };
  const load = async (requested?: PreparedPreset, preserveMix = false) => {
    const generation = ++loadGeneration.current;
    const [value, details] = await Promise.all([api<Project>(`/assets/${asset.id}/project`), api<ProductionInfo>(`/assets/${asset.id}/production`)]);
    if (generation !== loadGeneration.current) return;
    setProject(value); setInfo(details);
    if (preserveMix || requested && requested.version !== mixVersion.current) {
      if (requested) setReadyPreset(requested);
      setMixResetKey(previous => previous + 1);
      setMessage("声部已就绪，已保留当前配方，可按需要应用准备的伴唱。");
      return;
    }
    mixVersion.current++;
    setReadyPreset(undefined);
    setPreviewAsset("");
    setMix(requested ? { ...details.mix_defaults, gains: Object.fromEntries(requested.ids.map(id => [id, 0])) } : details.mix_defaults);
    setRecovery(readLocal(localKey));
    setMixResetKey(previous => previous + 1);
    if (!outputPreferences.current) setBurn(value.cues.length > 0);
    setMarkers(details.mix_defaults.markers.map((marker) => `${marker.time} ${marker.label}`).join("\n"));
    markDirty(!!requested);
  };
  const run = async (name: string, fn: () => Promise<unknown>) => {
    if (running.current) return;
    running.current = true; setBusy(name); setError(""); setMessage("");
    try { await fn(); } catch (cause) { setError((cause as Error).message); }
    finally { running.current = false; setBusy(""); }
  };
  useEffect(() => {
    void run("load", load);
    return () => { loadGeneration.current++; };
  }, [asset.id]);
  useEffect(() => {
    const warn = (event: BeforeUnloadEvent) => { if (dirty.current) event.preventDefault(); };
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, []);
  useEffect(() => {
    const job = jobs.find(item => item.id === previewJob);
    if (!job) return;
    if (job.status === "completed" && job.asset_id) {
      if (mixVersion.current === previewVersion.current) setPreviewAsset(job.asset_id);
      else setMessage("配方已修改，请再次生成试听。");
      setPreviewJob("");
    } else if (["failed", "cancelled"].includes(job.status)) { setError(job.error || "试听任务已取消"); setPreviewJob(""); }
  }, [jobs, previewJob]);
  const loadedJob = useRef(jobs.find(job => (job.project_id || job.source_asset_id || job.asset_id) === asset.id && ["separate", "stem"].includes(job.operation || "") && job.status === "completed")?.id);
  useEffect(() => {
    const job = jobs.find(job => (job.project_id || job.source_asset_id || job.asset_id) === asset.id && ["separate", "stem"].includes(job.operation || "") && job.status === "completed");
    if (!job || job.id === loadedJob.current) return;
    if (running.current) return;
    loadedJob.current = job.id;
    const requested = pendingPreset.current;
    const matching = requested?.jobId === job.id;
    const preserve = dirty.current || !!recovery || !!matching && requested.version !== mixVersion.current;
    pendingPreset.current = undefined;
    void run("load", () => load(matching ? requested : undefined, preserve));
  }, [jobs]);
  const update = (value: Partial<Mix>) => { if (mix) { setMix({ ...mix, ...value }); markDirty(true); } };
  const currentMix = (): Mix => {
    if (!mix) throw new Error("工程尚未载入");
    const parsed = markers.split(/\r?\n/).filter((line) => line.trim()).map((line) => {
      const match = /^(\d+(?:\.\d+)?)\s+(.+)$/.exec(line.trim());
      if (!match) throw new Error("段落格式为「秒数 名称」，例如 32.5 副歌。");
      return { time: Number(match[1]), label: match[2] };
    });
    return { ...mix, markers: parsed };
  };
  const save = async () => {
    if (!project || saving.current || activeJob) throw new Error("请等待当前歌曲任务完成。");
    const snapshot = currentMix();
    if (!dirty.current) return project;
    saving.current = true;
    try {
      const value = await api<Project>(`/assets/${asset.id}/edits`, { method: "PUT", body: JSON.stringify({ revision: project.revision, mix_settings: snapshot }) });
      setProject(value); markDirty(false); writeLocal(localKey, undefined); setRecovery(undefined); return value;
    } finally { saving.current = false; }
  };
  useEffect(() => { onActions?.({ save, discard: () => { writeLocal(localKey, undefined); markDirty(false); } }); });
  useEffect(() => {
    if (project && mix && dirty.current && !recovery) setDraftStored(writeLocal(localKey, { revision: project.revision, fingerprint: project.source_fingerprint, value: { mix, markers, format, burn }, savedAt: Date.now() }));
  }, [mix, markers, format, burn, project?.revision]);
  if (!project || !mix || !info) return <Stack spacing={2}><Button onClick={onBack}>返回资源库</Button>{error ? <Alert severity="error" action={<Button onClick={() => void run("load", load)}>重试</Button>}>{error}</Alert> : <Stack direction="row" spacing={2}><CircularProgress size={20} /><Typography>正在读取歌曲与音轨…</Typography></Stack>}</Stack>;
  const preparePreset = (ids: string[], label: string) => void run("separate", async () => {
    if (activeJob) throw new Error("请等待当前歌曲任务完成。");
    const separateMode = ids.includes("female") ? "male" : ids.includes("male") ? "female" : "all";
    const selectedModel = separateMode === "all" ? modelId : "gender";
    if (preflight && !await preflight([{ id: "separate", model_id: selectedModel }], { label: `准备${label}`, assetId: asset.id, revision: project.revision })) return;
    await save();
    const job = await post<Job>(`/assets/${asset.id}/separate`, { mode: separateMode, quality, model_id: selectedModel });
    pendingPreset.current = { jobId: job.id, ids, label, version: mixVersion.current };
    onJob(job); setMessage(`正在准备${label}；完成后会在配方保持不变时应用。`);
  });
  return <section className="production-page page-enter">
    <div className="section-heading"><div><Typography variant="h5">{asset.title}</Typography><Typography color="text.secondary">保存分轨、调整配方，为练唱、演出或后期制作输出。</Typography></div><Stack direction="row" spacing={1}><Button onClick={onBack}>返回资源库</Button><Button disabled={!!busy} onClick={() => { if (!dirty.current || window.confirm("重新载入会放弃未保存的配方，继续吗？")) void run("load", load); }}>重新载入</Button><Button variant="outlined" disabled={!!busy} onClick={() => void run("save", async () => { await save(); setMessage("混音配方已保存。"); })}>保存配方</Button></Stack></div>
    {recovery && <DraftRecovery draft={recovery} matches={draftMatches(recovery, project.revision || "", project.source_fingerprint as string | undefined)} onDiscard={() => { writeLocal(localKey, undefined); setRecovery(undefined); }} onRestore={() => { setMix(recovery.value.mix); setMarkers(recovery.value.markers); setFormat(recovery.value.format); setBurn(recovery.value.burn); markDirty(true); setRecovery(undefined); }} />}
    {dirty.current && <Typography role="status">{draftStored ? "未提交 · 已存本机草稿" : "未保存 · 本机草稿暂不可用"}</Typography>}
    {!Object.keys(mix.gains).length && <Alert severity="info">请启用至少一条音轨，再保存或导出混音。</Alert>}
    {activeJob && <Alert severity="info">{activeJob.stage} · 可在任务面板查看进度与取消。</Alert>}
    {outputJob && <Alert severity={outputJob.status === "failed" ? "error" : "info"} sx={{ mb: 2 }}>{outputJob.error || outputJob.stage}{outputJob.status === "completed" && outputJob.asset_id && <Button component="a" href={downloadUrl(outputJob.asset_id)} download>{exportJob ? "下载本次输出" : "下载最近输出"}</Button>}</Alert>}
    {error && <Alert severity="error" sx={{ mb: 2 }} onClose={() => setError("")}>{error}</Alert>}
    {message && <Alert severity="success" sx={{ mb: 2 }}>{message}</Alert>}
    {readyPreset && <Button disabled={!!busy || !!activeJob} onClick={() => { update({ gains: Object.fromEntries(readyPreset.ids.map(id => [id, 0])) }); setReadyPreset(undefined); }}>声部已就绪，应用{readyPreset.label}</Button>}
    <fieldset disabled={!!busy} className="production-grid">
      <div><Player asset={asset} project={project} settings={settings} compact onPreparePreset={info.can_separate ? preparePreset : undefined} onTime={setTime} mixResetKey={mixResetKey} initialTime={time} mixRecipe={mix}
        onTrackMixChange={(gains, singer_gains, singer_solo) => update({ gains, singer_gains, singer_solo })} />
        <div className="panel production-panel"><Typography variant="h6">声部混音</Typography>

          <Typography variant="body2" color="text.secondary">上方音轨混音台直接调整当前配方。轨道增益、静音、独奏与角色音量用于保存和导出；播放器总音量属于监听控制。原曲音轨实时试听，半音与速度处理由下方试听生成。</Typography>
          {!!(Object.keys(mix.singer_gains || {}).length || mix.singer_solo?.length) && <Alert severity="info" sx={{ mt: 2 }} action={<Button size="small" onClick={() => update({ singer_gains: {}, singer_solo: [] })}>重置角色音量</Button>}>配方已包含角色片段音量与独奏设置，将按歌词时间应用于男女声轨。</Alert>}
          <Stack direction="row" sx={{ gap: 1, mt: 2, alignItems: "center" }}><Button variant="contained" disabled={!!previewJob || !Object.keys(mix.gains).length} onClick={() => void run("preview", async () => { if (preflight && !await preflight([{ id: "produce" }], { label: "生成混音试听", assetId: asset.id, revision: project.revision })) return; previewVersion.current = mixVersion.current; const job = await post<Job>(`/assets/${asset.id}/preview-mix`, { revision: project.revision, mix: currentMix(), start: Math.min(time, project.duration - .1) }); setPreviewJob(job.id); setPreviewAsset(""); onJob(job); })}>{previewJob ? "正在制作试听…" : `从 ${time.toFixed(1)} 秒试听原曲 20 秒`}</Button></Stack>
          {previewAsset && <audio className="mix-preview-audio" aria-label={`处理后试听 · ${mix.key} 半音 · ${mix.tempo} 倍速`} controls src={mediaUrl(previewAsset)} />}
        </div>
        <details className="panel production-panel"><summary>分离模型与外部声部</summary>
          <Typography variant="body2" sx={{ my: 2 }}>增强模式使用更多重叠和去噪，耗时更长。分离结果需要试听；合唱与相近音色可能串音。重新分离保留原工程媒体。</Typography>
          <Stack direction="row" sx={{ gap: 1, flexWrap: "wrap" }}><TextField select label="提取声部" size="small" value={mode} onChange={(e) => { setMode(e.target.value); setModelId(e.target.value === "all" ? "vocal" : "gender"); }}><MenuItem value="all">伴奏与人声</MenuItem><MenuItem value="male">男声、女声 · 默认保留女声</MenuItem><MenuItem value="female">男声、女声 · 默认保留男声</MenuItem></TextField><TextField select label="分离模型" size="small" value={modelId} onChange={e => setModelId(e.target.value)}><MenuItem value="vocal" disabled={mode !== "all"}>UVR MDX · 伴奏 / 人声</MenuItem><MenuItem value="gender">BS-Roformer · 男声 / 女声</MenuItem><MenuItem value="unmixx" disabled>UNMIXX · 推理待接入</MenuItem><MenuItem value="medleyvox" disabled>MedleyVox · 推理待接入</MenuItem></TextField><TextField select label="分离质量" size="small" value={quality} onChange={(e) => setQuality(e.target.value)}><MenuItem value="standard">标准</MenuItem><MenuItem value="quality">增强</MenuItem></TextField><Button disabled={!info.can_separate} onClick={() => void run("separate", async () => { if (preflight && !await preflight([{ id: "separate", model_id: modelId }], { label: "分离声部", assetId: asset.id, revision: project.revision })) return; if (dirty.current) await save(); onJob(await post<Job>(`/assets/${asset.id}/separate`, { mode, quality, model_id: modelId })); setMessage("分离已加入任务，完成后在草稿安全时原地更新音轨。"); })}>重新分离</Button></Stack>
          {!info.can_separate && <Typography variant="body2" sx={{ mt: 1 }}>这个工程没有保存原始音轨。可以重新导入源素材制作，或添加已有声部。</Typography>}
          {info.inference && <Typography variant="caption">最近处理设备：{info.inference.device} · {info.inference.stages?.map((stage) => stage.backend).join(" / ")}</Typography>}
          <Stack direction="row" sx={{ gap: 1, mt: 3, alignItems: "center" }}><TextField select size="small" label="外部声部" value={stemName} onChange={(e) => setStemName(e.target.value)}>{[["harmony", "和声"], ["drums", "鼓"], ["bass", "贝司"], ["guitar", "吉他"], ["keys", "键盘"], ["other", "其他乐器"]].map(([value, label]) => <MenuItem key={value} value={value}>{label}</MenuItem>)}</TextField><Button onClick={() => file.current?.click()}>导入音轨</Button></Stack>
          <Typography variant="caption" color="text.secondary">导入音轨应从原歌曲的零秒开始，保持原调与原速；结尾会补齐或截到歌曲时长。</Typography>
          <input ref={file} type="file" hidden accept="audio/*,.wav,.flac,.mp3,.m4a,.ogg,.opus" onChange={(event) => { const selected = event.target.files?.[0]; event.target.value = ""; if (!selected) return; void run("stem", async () => { if (dirty.current) await save(); const uploaded = await api<{ id: string }>("/uploads", { method: "POST", headers: { "X-Filename": encodeURIComponent(selected.name), "Content-Type": "application/octet-stream" }, body: selected }); onJob(await post<Job>(`/assets/${asset.id}/stems`, { upload_id: uploaded.id, name: stemName })); setMessage("声部导入已加入任务，完成后在草稿安全时原地更新音轨。"); }); }} />
        </details>
      </div>
      <div><div className="panel production-panel"><Typography variant="h6">调性与速度</Typography><div className="option-grid" style={{ marginTop: 20 }}>
        <TextField type="number" label="升降调（半音）" value={mix.key} slotProps={{ htmlInput: { min: -12, max: 12, step: 1 } }} onChange={(e) => update({ key: Number(e.target.value) })} />
        <TextField type="number" label="速度倍率" value={mix.tempo} slotProps={{ htmlInput: { min: .5, max: 1.5, step: .05 } }} onChange={(e) => update({ tempo: Number(e.target.value) })} />
        </div><details><summary>导出音频参数 · {mix.sample_rate / 1000} kHz · {mix.quality === "rubberband" ? "Rubber Band" : "标准重采样"}</summary><div className="option-grid">
        <TextField select label="音高处理" value={mix.quality} onChange={(e) => update({ quality: e.target.value as Mix["quality"] })}><MenuItem value="rubberband" disabled={!info.quality.rubberband}>Rubber Band · 保持共振峰</MenuItem><MenuItem value="standard">标准重采样</MenuItem></TextField>
        <TextField select label="采样率" value={mix.sample_rate} onChange={(e) => update({ sample_rate: Number(e.target.value) as Mix["sample_rate"] })}><MenuItem value={48000}>48 kHz · 视频 / DAW</MenuItem><MenuItem value={44100}>44.1 kHz · 音乐</MenuItem></TextField>
      </div></details><Typography variant="caption" color="text.secondary">数值相对原始音轨。导出时声音、视频、歌词与段落标记一起调整速度。</Typography></div>
      <details className="panel production-panel"><summary>节拍与排练段落 · {mix.click_source === "structure" ? "歌曲结构" : `${mix.bpm || "未设置"} BPM`} · {mix.click ? "节拍器开启" : "节拍器关闭"}</summary><div className="option-grid" style={{ marginTop: 20 }}>
        <TextField select label="节拍来源" value={mix.click_source || "fixed"} onChange={e => update({ click_source: e.target.value as "fixed" | "structure" })}><MenuItem value="fixed">手填固定 BPM</MenuItem><MenuItem value="structure">已保存的歌曲结构</MenuItem></TextField>
        <TextField type="number" label="原曲 BPM" value={mix.bpm ?? ""} onChange={(e) => update({ bpm: e.target.value === "" ? null : Number(e.target.value) })} slotProps={{ htmlInput: { min: 40, max: 240 } }} />
        <TextField type="number" label="每小节拍数" value={mix.beats_per_bar} onChange={(e) => update({ beats_per_bar: Number(e.target.value) })} slotProps={{ htmlInput: { min: 2, max: 12 } }} />
        <TextField type="number" label="第一拍时间（秒）" value={mix.beat_offset} onChange={(e) => update({ beat_offset: Number(e.target.value) })} slotProps={{ htmlInput: { min: 0, step: .01 } }} />
        <FormControlLabel label="混音加入节拍器" control={<Checkbox checked={mix.click} onChange={(_, click) => update({ click })} />} />
      </div><TextField sx={{ mt: 2 }} fullWidth multiline minRows={3} label="段落标记（秒数 名称）" placeholder="0 前奏\n32.5 副歌" value={markers} onChange={(e) => { setMarkers(e.target.value); markDirty(true); }} /><Button size="small" onClick={() => { setMarkers(`${markers}${markers ? "\n" : ""}${time.toFixed(2)} 新段落`); markDirty(true); }}>在播放位置添加段落</Button><Typography variant="caption" component="p" color="text.secondary">歌曲结构使用已保存的拍点与小节重音，人工校正需先确认应用。固定 BPM 使用上方设置。DAW 包独立导出节拍轨，并保留原曲与变速后的拍点、小节秒数。</Typography></details>
      <div className="panel production-panel"><Typography variant="h6">输出资源</Typography><TextField select fullWidth sx={{ my: 2 }} label="用途" value={format} onChange={(e) => setFormat(e.target.value)}><MenuItem value="video">KTV / 投屏 MP4</MenuItem><MenuItem value="audio">无损混音 WAV · 24 bit</MenuItem><MenuItem value="stems">DAW 分轨包 · WAV / 标记 / 配方</MenuItem><MenuItem value="project">完整可携带工程 ZIP</MenuItem></TextField>
        {format === "video" && <FormControlLabel label="烧录当前歌词" control={<Checkbox checked={burn} onChange={(_, checked) => setBurn(checked)} />} />}
        <Button variant="contained" fullWidth disabled={!!activeJob || format !== "project" && !Object.keys(mix.gains).length} onClick={() => void run("export", async () => { if (preflight && !await preflight([{ id: format === "project" ? "export" : "produce" }], { label: "导出作品", assetId: asset.id, revision: project.revision })) return; const snapshot = currentMix(); const saved = await save(); const job = await post<Job>(`/assets/${asset.id}/produce`, { revision: saved.revision, format, mix: snapshot, burn_subtitles: format === "video" && burn }); setExportJob(job.id); onJob(job); setMessage("已保存有效配方，输出完成后可在这里下载。"); })}>保存并导出</Button>
        <Typography variant="body2" color="text.secondary" sx={{ mt: 2 }}>DAW 包的各轨具有相同起点、长度与采样率，附带配方说明。请在宿主中从零秒导入；原始分轨与导出配方均保留。</Typography>
      </div></div>
    </fieldset>
  </section>;
}

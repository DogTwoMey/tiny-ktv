import { useEffect, useRef, useState } from "react";
import { Alert, Button, Checkbox, Chip, CircularProgress, FormControlLabel, MenuItem, Slider, Stack, TextField, Typography } from "@mui/material";
import { api, mediaUrl, post } from "./api";
import type { Asset, Job, Project, Settings, StudioState } from "./types";
import Player from "./Player";

interface Mix {
  key: number; tempo: number; gains: Record<string, number>; sample_rate: 44100 | 48000;
  singer_gains?: Record<string, number>; singer_solo?: string[];
  quality: "standard" | "rubberband"; bpm: number | null; beats_per_bar: number;
  beat_offset: number; markers: { time: number; label: string }[]; click: boolean;
}
interface ProductionInfo {
  stems: { id: string; label: string; available: boolean }[];
  mix_defaults: Mix; quality: { rubberband: boolean }; can_separate: boolean;
  inference?: { device: string; stages?: { model: string; backend: string }[] };
}
interface Props { asset: Asset; settings: Settings; onJob: (job: Job) => void; onDirty: (dirty: boolean) => void; onBack: () => void }

export default function Production({ asset, settings, onJob, onDirty, onBack }: Props) {
  const [project, setProject] = useState<Project>();
  const [info, setInfo] = useState<ProductionInfo>();
  const [mix, setMix] = useState<Mix>();
  const [markers, setMarkers] = useState("");
  const [time, setTime] = useState(0);
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const [format, setFormat] = useState("video");
  const [burn, setBurn] = useState(true);
  const [mode, setMode] = useState("all");
  const [quality, setQuality] = useState("standard");
  const [stemName, setStemName] = useState("harmony");
  const [previewJob, setPreviewJob] = useState("");
  const [previewAsset, setPreviewAsset] = useState("");
  const [mixResetKey, setMixResetKey] = useState(0);
  const file = useRef<HTMLInputElement>(null);
  const dirty = useRef(false);
  const loadGeneration = useRef(0);
  const mixVersion = useRef(0);
  const previewVersion = useRef(0);
  const markDirty = (value: boolean) => {
    dirty.current = value; onDirty(value);
    if (value) { mixVersion.current++; setPreviewAsset(""); }
  };
  const load = async () => {
    const generation = ++loadGeneration.current;
    const [value, details] = await Promise.all([api<Project>(`/assets/${asset.id}/project`), api<ProductionInfo>(`/assets/${asset.id}/production`)]);
    if (generation !== loadGeneration.current) return;
    mixVersion.current++;
    setPreviewAsset("");
    setProject(value); setInfo(details); setMix(details.mix_defaults);
    setMixResetKey(previous => previous + 1);
    setBurn(value.cues.length > 0);
    setMarkers(details.mix_defaults.markers.map((marker) => `${marker.time} ${marker.label}`).join("\n"));
    markDirty(false);
  };
  const run = async (name: string, fn: () => Promise<unknown>) => {
    setBusy(name); setError(""); setMessage("");
    try { await fn(); } catch (cause) { setError((cause as Error).message); }
    finally { setBusy(""); }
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
    if (!previewJob) return;
    let active = true, pending = false;
    const check = async () => {
      if (pending) return;
      pending = true;
      try {
        const state = await api<StudioState>("/state");
        const job = state.jobs.find((item) => item.id === previewJob);
        if (!active || !job) return;
        if (job.status === "completed" && job.asset_id) {
          if (mixVersion.current === previewVersion.current) setPreviewAsset(job.asset_id);
          else setMessage("配方已修改，请再次生成试听。");
          setPreviewJob(""); onJob(job);
        }
        else if (["failed", "cancelled"].includes(job.status)) { setError(job.error || "试听任务已取消"); setPreviewJob(""); }
      } catch (cause) { if (active) { setError((cause as Error).message); setPreviewJob(""); } }
      finally { pending = false; }
    };
    const timer = setInterval(() => void check(), 1500);
    return () => { active = false; clearInterval(timer); };
  }, [previewJob]);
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
    const value = await api<Project>(`/assets/${asset.id}/project`, { method: "PUT", body: JSON.stringify({ ...project, mix_settings: currentMix() }) });
    setProject(value); markDirty(false);
  };
  if (!project || !mix || !info) return <Stack spacing={2}><Button onClick={onBack}>返回资源库</Button>{error ? <Alert severity="error" action={<Button onClick={() => void run("load", load)}>重试</Button>}>{error}</Alert> : <CircularProgress />}</Stack>;
  const available = new Set(info.stems.filter((stem) => stem.available).map((stem) => stem.id));
  const presets: { label: string; gains: Record<string, number> }[] = [
    { label: "纯伴奏", gains: { instrumental: 0 } },
    { label: "我唱男声", gains: { instrumental: 0, female: 0 } },
    { label: "我唱女声", gains: { instrumental: 0, male: 0 } },
    { label: "人声学习", gains: { vocals: 0 } },
    { label: "原声", gains: { source: 0 } },
    { label: "当前混音", gains: { processed: 0 } },
  ];
  return <section className="production-page page-enter">
    <div className="section-heading"><div><Typography variant="h5">{asset.title}</Typography><Typography color="text.secondary">保存分轨、调整配方，为练唱、演出或后期制作输出。</Typography></div><Stack direction="row" spacing={1}><Button onClick={onBack}>返回资源库</Button><Button disabled={!!busy} onClick={() => { if (!dirty.current || window.confirm("重新载入会放弃未保存的配方，继续吗？")) void run("load", load); }}>重新载入</Button><Button variant="outlined" disabled={!!busy} onClick={() => void run("save", async () => { await save(); setMessage("混音配方已保存。"); })}>保存配方</Button></Stack></div>
    {error && <Alert severity="error" sx={{ mb: 2 }} onClose={() => setError("")}>{error}</Alert>}
    {message && <Alert severity="success" sx={{ mb: 2 }}>{message}</Alert>}
    <fieldset disabled={!!busy} className="production-grid">
      <div><Player asset={asset} project={project} settings={settings} compact onTime={setTime} mixResetKey={mixResetKey}
        onApplyTrackMix={(gains, singer_gains, singer_solo) => { update({ gains, singer_gains, singer_solo }); setMessage("已将音轨组合与角色音量应用到混音配方；保存后即可生成资源。"); }} />
        <div className="panel production-panel"><Typography variant="h6">声部混音</Typography>
          <Stack direction="row" sx={{ flexWrap: "wrap", gap: 1, my: 2 }}>{presets.map((preset) => <Button key={preset.label} size="small" disabled={Object.keys(preset.gains).some((id) => !available.has(id))} onClick={() => update({ gains: preset.gains as Record<string, number> })}>{preset.label}</Button>)}</Stack>
          {info.stems.filter((stem) => stem.available).map((stem) => <div className="mixer-row" key={stem.id}>
            <FormControlLabel control={<Checkbox checked={stem.id in mix.gains} onChange={(_, checked) => { const gains = { ...mix.gains }; if (checked) gains[stem.id] = 0; else delete gains[stem.id]; update({ gains }); }} />} label={stem.label} />
            <Slider aria-label={`${stem.label}增益`} disabled={!(stem.id in mix.gains)} value={mix.gains[stem.id] ?? 0} min={-60} max={12} step={.5} valueLabelDisplay="auto" valueLabelFormat={(value) => `${value} dB`} onChange={(_, value) => update({ gains: { ...mix.gains, [stem.id]: Number(value) } })} />
            <span>{stem.id in mix.gains ? `${mix.gains[stem.id]} dB` : "静音"}</span>
          </div>)}
          <Typography variant="caption" color="text.secondary">原声、当前混音与完整人声包含重复声部。选择所需分轨即可；“我唱男声”保留女声伴唱。上方音轨可实时试听并应用到混音配方，播放器总音量不计入导出；下方试听使用当前配方。</Typography>
          {!!(Object.keys(mix.singer_gains || {}).length || mix.singer_solo?.length) && <Alert severity="info" sx={{ mt: 2 }} action={<Button size="small" onClick={() => update({ singer_gains: {}, singer_solo: [] })}>重置角色音量</Button>}>配方已包含角色片段音量与独奏设置，将按歌词时间应用于男女声轨。</Alert>}
          <Stack direction="row" sx={{ gap: 1, mt: 2, alignItems: "center" }}><Button variant="contained" disabled={!!previewJob || !Object.keys(mix.gains).length} onClick={() => void run("preview", async () => { previewVersion.current = mixVersion.current; const job = await post<Job>(`/assets/${asset.id}/preview-mix`, { mix: currentMix(), start: Math.min(time, project.duration - .1) }); setPreviewJob(job.id); setPreviewAsset(""); onJob(job); })}>{previewJob ? "正在制作试听…" : `从 ${time.toFixed(1)} 秒试听原曲 20 秒`}</Button></Stack>
          {previewAsset && <audio className="mix-preview-audio" aria-label="当前混音试听" controls src={mediaUrl(previewAsset)} />}
        </div>
        <details className="panel production-panel"><summary>分离模型与外部声部</summary>
          <Typography variant="body2" sx={{ my: 2 }}>增强模式使用更多重叠和去噪，耗时更长。分离结果需要试听；合唱与相近音色可能串音。重新分离保留原工程媒体。</Typography>
          <Stack direction="row" sx={{ gap: 1, flexWrap: "wrap" }}><TextField select label="提取声部" size="small" value={mode} onChange={(e) => setMode(e.target.value)}><MenuItem value="all">伴奏与人声</MenuItem><MenuItem value="male">男声、女声 · 默认保留女声</MenuItem><MenuItem value="female">男声、女声 · 默认保留男声</MenuItem></TextField><TextField select label="分离质量" size="small" value={quality} onChange={(e) => setQuality(e.target.value)}><MenuItem value="standard">标准</MenuItem><MenuItem value="quality">增强</MenuItem></TextField><Button disabled={!info.can_separate} onClick={() => void run("separate", async () => { if (dirty.current) await save(); onJob(await post<Job>(`/assets/${asset.id}/separate`, { mode, quality })); setMessage("分离已加入任务，完成后重新载入以选择新声部。"); })}>重新分离</Button></Stack>
          {!info.can_separate && <Typography variant="body2" sx={{ mt: 1 }}>这个工程没有保存原始音轨。可以重新导入源素材制作，或添加已有声部。</Typography>}
          {info.inference && <Typography variant="caption">最近处理设备：{info.inference.device} · {info.inference.stages?.map((stage) => stage.backend).join(" / ")}</Typography>}
          <Stack direction="row" sx={{ gap: 1, mt: 3, alignItems: "center" }}><TextField select size="small" label="外部声部" value={stemName} onChange={(e) => setStemName(e.target.value)}>{[["harmony", "和声"], ["drums", "鼓"], ["bass", "贝司"], ["guitar", "吉他"], ["keys", "键盘"], ["other", "其他乐器"]].map(([value, label]) => <MenuItem key={value} value={value}>{label}</MenuItem>)}</TextField><Button onClick={() => file.current?.click()}>导入音轨</Button></Stack>
          <Typography variant="caption" color="text.secondary">导入音轨应从原歌曲的零秒开始，保持原调与原速；结尾会补齐或截到歌曲时长。</Typography>
          <input ref={file} type="file" hidden accept="audio/*,.wav,.flac,.mp3,.m4a,.ogg,.opus" onChange={(event) => { const selected = event.target.files?.[0]; event.target.value = ""; if (!selected) return; void run("stem", async () => { if (dirty.current) await save(); const uploaded = await api<{ id: string }>("/uploads", { method: "POST", headers: { "X-Filename": encodeURIComponent(selected.name), "Content-Type": "application/octet-stream" }, body: selected }); onJob(await post<Job>(`/assets/${asset.id}/stems`, { upload_id: uploaded.id, name: stemName })); setMessage("声部导入已加入任务，完成后重新载入。"); }); }} />
        </details>
      </div>
      <div><div className="panel production-panel"><Typography variant="h6">调性与速度</Typography><div className="option-grid" style={{ marginTop: 20 }}>
        <TextField type="number" label="升降调（半音）" value={mix.key} slotProps={{ htmlInput: { min: -12, max: 12, step: 1 } }} onChange={(e) => update({ key: Number(e.target.value) })} />
        <TextField type="number" label="速度倍率" value={mix.tempo} slotProps={{ htmlInput: { min: .5, max: 1.5, step: .05 } }} onChange={(e) => update({ tempo: Number(e.target.value) })} />
        <TextField select label="音高处理" value={mix.quality} onChange={(e) => update({ quality: e.target.value as Mix["quality"] })}><MenuItem value="rubberband" disabled={!info.quality.rubberband}>Rubber Band · 保持共振峰</MenuItem><MenuItem value="standard">标准重采样</MenuItem></TextField>
        <TextField select label="采样率" value={mix.sample_rate} onChange={(e) => update({ sample_rate: Number(e.target.value) as Mix["sample_rate"] })}><MenuItem value={48000}>48 kHz · 视频 / DAW</MenuItem><MenuItem value={44100}>44.1 kHz · 音乐</MenuItem></TextField>
      </div><Typography variant="caption" color="text.secondary">数值相对原始音轨。导出时声音、视频、歌词与段落标记一起调整速度。</Typography></div>
      <div className="panel production-panel"><Typography variant="h6">乐队排练与段落</Typography><div className="option-grid" style={{ marginTop: 20 }}>
        <TextField type="number" label="原曲 BPM" value={mix.bpm ?? ""} onChange={(e) => update({ bpm: e.target.value === "" ? null : Number(e.target.value) })} slotProps={{ htmlInput: { min: 40, max: 240 } }} />
        <TextField type="number" label="每小节拍数" value={mix.beats_per_bar} onChange={(e) => update({ beats_per_bar: Number(e.target.value) })} slotProps={{ htmlInput: { min: 2, max: 12 } }} />
        <TextField type="number" label="第一拍时间（秒）" value={mix.beat_offset} onChange={(e) => update({ beat_offset: Number(e.target.value) })} slotProps={{ htmlInput: { min: 0, step: .01 } }} />
        <FormControlLabel label="混音加入节拍器" control={<Checkbox checked={mix.click} onChange={(_, click) => update({ click })} />} />
      </div><TextField sx={{ mt: 2 }} fullWidth multiline minRows={3} label="段落标记（秒数 名称）" placeholder="0 前奏\n32.5 副歌" value={markers} onChange={(e) => { setMarkers(e.target.value); markDirty(true); }} /><Button size="small" onClick={() => { setMarkers(`${markers}${markers ? "\n" : ""}${time.toFixed(2)} 新段落`); markDirty(true); }}>在播放位置添加段落</Button><Typography variant="caption" component="p" color="text.secondary">节拍器使用恒定 BPM；自由速度歌曲需在 DAW 中编辑速度图。DAW 包的节拍轨独立导出。</Typography></div>
      <div className="panel production-panel"><Typography variant="h6">输出资源</Typography><TextField select fullWidth sx={{ my: 2 }} label="用途" value={format} onChange={(e) => setFormat(e.target.value)}><MenuItem value="video">KTV / 投屏 MP4</MenuItem><MenuItem value="audio">无损混音 WAV · 24 bit</MenuItem><MenuItem value="stems">DAW 分轨包 · WAV / 标记 / 配方</MenuItem><MenuItem value="project">完整可携带工程 ZIP</MenuItem></TextField>
        {format === "video" && <FormControlLabel label="烧录当前歌词" control={<Checkbox checked={burn} onChange={(_, checked) => setBurn(checked)} />} />}
        <Button variant="contained" fullWidth disabled={format !== "project" && !Object.keys(mix.gains).length} onClick={() => void run("export", async () => { await save(); onJob(await post<Job>(`/assets/${asset.id}/produce`, { format, mix: currentMix(), burn_subtitles: format === "video" && burn })); setMessage("导出已加入任务，完成后在资源库下载。"); })}>生成资源</Button>
        <Typography variant="body2" color="text.secondary" sx={{ mt: 2 }}>DAW 包的各轨具有相同起点、长度与采样率，附带配方说明。请在宿主中从零秒导入；原始分轨与导出配方均保留。</Typography>
      </div></div>
    </fieldset>
  </section>;
}

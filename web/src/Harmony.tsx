import { useEffect, useRef, useState } from "react";
import { Alert, Button, Checkbox, Chip, CircularProgress, FormControlLabel, MenuItem, Slider, Stack, TextField, Typography } from "@mui/material";
import { api, post, readToken } from "./api";
import { formatTime } from "./lyrics";
import { activeSegmentIndex, chordLabel, chordNotes, chordRoman, noteNames, songHarmonyMidi, type SongHarmony } from "./musicTheory";
import { leadSheetBars, leadSheetSvg } from "./leadSheet";
import { cueText, singerLabel } from "./lyrics";
import type { Asset, Job, Project } from "./types";
import Waveform from "./Waveform";

type Segment = SongHarmony["segments"][number];
interface Result { analysis: SongHarmony | null; revision: string; source_changed: boolean; job_id?: string }
interface Props { assets: Asset[]; initialAssetId?: string; jobs: Job[]; onJob: (job: Job) => void; onDirty: (dirty: boolean) => void; onCreate: () => void }
const qualities = [["maj", "大三和弦"], ["min", "小三和弦"], ["7", "属七和弦"], ["maj7", "大七和弦"], ["min7", "小七和弦"], ["dim", "减三和弦"], ["sus2", "挂二和弦"], ["sus4", "挂四和弦"], ["N", "未确定 / 无和弦"]];

// Draw pitch-class energy without adding thousands of elements to the timeline.
function Chroma({ analysis, time, onSeek, concealed }: { analysis: SongHarmony; time: number; onSeek: (time: number) => void; concealed: boolean }) {
  const canvas = useRef<HTMLCanvasElement>(null);
  useEffect(() => {
    const context = canvas.current?.getContext("2d");
    if (!context || !canvas.current) return;
    const width = canvas.current.width;
    context.clearRect(0, 0, width, 120);
    if (concealed) return;
    analysis.chroma.forEach((frame, index) => {
      const next = analysis.chroma[index + 1]?.time ?? analysis.duration;
      frame.values.forEach((value, pitch) => {
        context.fillStyle = `hsl(${195 - value * 45} 45% ${12 + value * 65}%)`;
        context.fillRect(frame.time / analysis.duration * width, (11 - pitch) * 10, Math.max(1, (next - frame.time) / analysis.duration * width), 10);
      });
    });
  }, [analysis, concealed]);
  return <div className="song-chroma-row"><div className="chroma-labels" aria-hidden="true">{[...noteNames].reverse().map((note) => <span key={note}>{concealed ? "·" : note}</span>)}</div>
    <div className="song-chroma" role="slider" aria-label="音级能量时间定位" tabIndex={0} aria-valuemin={0} aria-valuemax={analysis.duration} aria-valuenow={Math.min(time, analysis.duration)} onPointerDown={(event) => {
      const bounds = event.currentTarget.getBoundingClientRect();
      onSeek(Math.max(0, Math.min(analysis.duration, (event.clientX - bounds.left) / bounds.width * analysis.duration)));
    }} onKeyDown={(event) => {
      const target = event.key === "ArrowRight" ? time + 1 : event.key === "ArrowLeft" ? time - 1 : event.key === "Home" ? 0 : event.key === "End" ? analysis.duration : null;
      if (target !== null) { event.preventDefault(); onSeek(Math.max(0, Math.min(analysis.duration, target))); }
    }}><canvas ref={canvas} width={1200} height={120} role="img" aria-label={concealed ? "听辨中，音级提示已隐藏" : "十二音级随时间的能量，亮色表示较强"} />
      {concealed && <span className="chroma-hidden">先听原曲，再查看音级与和弦</span>}<i className="harmony-playhead" style={{ left: `${time / analysis.duration * 100}%` }} /></div>
  </div>;
}

export default function Harmony({ assets, initialAssetId, jobs, onJob, onDirty, onCreate }: Props) {
  const songs = assets.filter((asset) => asset.kind !== "bundle");
  const [assetId, setAssetId] = useState(initialAssetId || songs[0]?.id || "");
  const [result, setResult] = useState<Result>();
  const [analysis, setAnalysis] = useState<SongHarmony>();
  const [lyricProject, setLyricProject] = useState<Project>();
  const [scoreBpm, setScoreBpm] = useState("");
  const [scoreBeats, setScoreBeats] = useState(4);
  const [scoreOffset, setScoreOffset] = useState(0);
  const [source, setSource] = useState("auto");
  const [busy, setBusy] = useState(false);
  const [jobId, setJobId] = useState("");
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const [selected, setSelected] = useState(0);
  const [time, setTime] = useState(0);
  const [rate, setRate] = useState(1);
  const [playing, setPlaying] = useState(false);
  const [follow, setFollow] = useState(true);
  const [loop, setLoop] = useState(false);
  const [quiz, setQuiz] = useState(false);
  const [revealed, setRevealed] = useState(false);
  const [answerRoot, setAnswerRoot] = useState(0);
  const [answerQuality, setAnswerQuality] = useState("maj");
  const [answerMessage, setAnswerMessage] = useState("");
  const [page, setPage] = useState(0);
  const [zoom, setZoom] = useState(1);
  const [startDraft, setStartDraft] = useState("");
  const [endDraft, setEndDraft] = useState("");
  const audio = useRef<HTMLAudioElement>(null);
  const position = useRef(0);
  const restorePosition = useRef<number | null>(null);
  position.current = time;
  const synth = useRef<AudioContext | null>(null);
  const dirty = useRef(false);
  const generation = useRef(0);
  const asset = songs.find((song) => song.id === assetId);
  const job = jobs.find((value) => value.id === jobId);
  const pending = busy || (!!jobId && !job) || !!job && ["queued", "running"].includes(job.status);
  const concealed = quiz && !revealed;
  const segment = analysis?.segments[selected];
  const startValue = startDraft.trim() ? Number(startDraft) : NaN;
  const endValue = endDraft.trim() ? Number(endDraft) : NaN;
  const timingDraft = !!segment && (startValue !== segment.start || endValue !== segment.end);
  const timingValid = !!analysis && Number.isFinite(startValue) && Number.isFinite(endValue)
    && (analysis.segments[selected - 1]?.end || 0) <= startValue && startValue < endValue
    && endValue <= (analysis.segments[selected + 1]?.start ?? analysis.duration);
  const currentIndex = analysis ? activeSegmentIndex(analysis.segments, time) : -1;
  const markDirty = (value: boolean) => { dirty.current = value; onDirty(value); };
  const updatePlayback = (media: HTMLAudioElement) => {
    if (restorePosition.current !== null) return;
    if (loop && segment && media.currentTime >= segment.end) media.currentTime = segment.start;
    if (media.dataset.stopAt && media.currentTime >= Number(media.dataset.stopAt)) { media.pause(); delete media.dataset.stopAt; }
    setTime(media.currentTime);
  };

  const load = async () => {
    const request = ++generation.current;
    setBusy(true); setError("");
    try {
      const value = await api<Result>(`/assets/${assetId}/harmony`);
      const lyrics = asset?.kind === "project" ? await api<Project>(`/assets/${assetId}/project`) : undefined;
      if (request !== generation.current) return;
      if (value.revision !== result?.revision) restorePosition.current = position.current;
      setResult(value); setAnalysis(value.analysis || undefined); setSelected(0); setPage(0);
      setLyricProject(lyrics);
      setStartDraft(String(value.analysis?.segments[0]?.start ?? "")); setEndDraft(String(value.analysis?.segments[0]?.end ?? ""));
      setJobId(value.job_id || ""); setLoop(false); setRevealed(false); setAnswerMessage(""); markDirty(false);
    } catch (cause) { if (request === generation.current) setError((cause as Error).message); }
    finally { if (request === generation.current) setBusy(false); }
  };
  useEffect(() => {
    restorePosition.current = null; position.current = 0;
    setResult(undefined); setAnalysis(undefined); setLyricProject(undefined); setTime(0); setJobId(""); setMessage("");
    setPlaying(false); setLoop(false); setQuiz(false); setFollow(true); setSource("auto");
    if (assetId) void load();
    return () => { generation.current++; };
  }, [assetId]);
  useEffect(() => {
    if (!job || ["queued", "running"].includes(job.status)) return;
    setJobId("");
    if (["completed", "review"].includes(job.status)) void load();
    else setError(job.error || "分析已取消，已保存结果保持不变。");
  }, [job?.id, job?.status]);
  useEffect(() => {
    const warn = (event: BeforeUnloadEvent) => { if (dirty.current) event.preventDefault(); };
    window.addEventListener("beforeunload", warn);
    return () => { window.removeEventListener("beforeunload", warn); void synth.current?.close(); };
  }, []);
  useEffect(() => { if (audio.current) { audio.current.playbackRate = rate; audio.current.preservesPitch = true; } }, [rate, assetId, result?.revision]);
  useEffect(() => {
    let frame = 0;
    const tick = () => {
      const media = audio.current;
      if (media) updatePlayback(media);
      frame = requestAnimationFrame(tick);
    };
    if (playing) frame = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(frame);
  }, [playing, loop, segment?.start, segment?.end]);
  useEffect(() => { if (follow && currentIndex >= 0 && !loop) { setSelected(currentIndex); setPage(Math.floor(currentIndex / 40)); } }, [follow, currentIndex, loop]);
  useEffect(() => { setRevealed(false); setAnswerMessage(""); }, [selected, quiz]);
  useEffect(() => { setStartDraft(String(segment?.start ?? "")); setEndDraft(String(segment?.end ?? "")); }, [selected, segment?.start, segment?.end]);

  const seek = (position: number) => {
    if (audio.current) { audio.current.currentTime = position; delete audio.current.dataset.stopAt; }
    setTime(position);
    if (segment && (position < segment.start || position >= segment.end)) setLoop(false);
  };
  const selectSegment = (index: number) => {
    if (!analysis) return;
    if (timingDraft) { setError("请先应用或还原当前片段的起止时间。"); return; }
    setSelected(index); setFollow(false); setPage(Math.floor(index / 40)); setLoop(false); seek(analysis.segments[index].start);
  };
  const playSegment = async (repeat = false) => {
    if (!segment || !audio.current || timingDraft) return;
    await synth.current?.suspend();
    setFollow(false); setLoop(repeat); audio.current.currentTime = segment.start;
    if (!repeat) audio.current.dataset.stopAt = String(segment.end); else delete audio.current.dataset.stopAt;
    try { await audio.current.play(); } catch { setError("请再次点击播放，允许浏览器播放音频。"); }
  };
  const audition = async (notes: number[], arpeggio = false) => {
    if (!notes.length) return;
    audio.current?.pause(); setError("");
    try {
      await synth.current?.close();
      const context = new AudioContext(); synth.current = context; await context.resume();
      notes.forEach((note, index) => {
        const start = context.currentTime + .05 + (arpeggio ? index * .45 : 0);
        const oscillator = context.createOscillator(), gain = context.createGain();
        oscillator.type = "triangle"; oscillator.frequency.value = 440 * 2 ** ((note - 69) / 12);
        gain.gain.setValueAtTime(0, start); gain.gain.linearRampToValueAtTime(.10 / notes.length, start + .02);
        gain.gain.exponentialRampToValueAtTime(.001, start + 1.3);
        oscillator.connect(gain).connect(context.destination); oscillator.start(start); oscillator.stop(start + 1.4);
      });
    } catch (cause) { setError((cause as Error).message); }
  };
  const edit = (value: Partial<Segment>) => {
    if (!analysis || !segment || pending) return;
    setFollow(false); setLoop(false);
    setAnalysis({ ...analysis, segments: analysis.segments.map((item, index) => index === selected ? { ...item, ...value, reviewed: true } : item) }); markDirty(true);
  };
  const download = (blob: Blob, suffix: string, kind = "harmony") => {
    const url = URL.createObjectURL(blob), link = document.createElement("a");
    link.href = url; link.download = `${asset?.title || "song"}-${kind}.${suffix}`;
    document.body.append(link); link.click(); link.remove(); setTimeout(() => URL.revokeObjectURL(url), 1000);
  };
  const audioUrl = `/api/assets/${encodeURIComponent(assetId)}/harmony/audio?${new URLSearchParams({ token: readToken(), revision: result?.revision || "" })}`;
  const visibleSegments = analysis?.segments.slice(page * 40, (page + 1) * 40) || [];
  const visibleCue = lyricProject?.cues.find(cue => cue.start <= time && time < cue.end)
    || lyricProject?.cues.find(cue => cue.start > time && cue.start - time < 3);

  return <section className="page-enter harmony-page song-harmony">
    <div className="section-heading"><div><Typography variant="h4">和声练习</Typography><Typography color="text.secondary">解析歌曲的和弦进行，沿时间轴查看、循环听辨和校正。</Typography></div><Button onClick={onCreate}>导入歌曲</Button></div>
    <div className="panel harmony-toolbar">
      <TextField select fullWidth label="练习歌曲" value={assetId} disabled={busy} onChange={(event) => {
        if (dirty.current && !window.confirm("和声分析还有未保存的修改，确认切换歌曲吗？")) return;
        markDirty(false); void synth.current?.suspend(); setAssetId(event.target.value);
      }}>{songs.map((song) => <MenuItem key={song.id} value={song.id}>{song.title}</MenuItem>)}</TextField>
      <TextField select label="分析音轨" value={source} disabled={pending} onChange={(event) => setSource(event.target.value)} sx={{ minWidth: 190 }}><MenuItem value="auto">自动 · 优先伴奏</MenuItem><MenuItem value="source">原始歌曲</MenuItem><MenuItem value="instrumental" disabled={asset?.kind !== "project"}>工程伴奏</MenuItem></TextField>
      <Button variant="contained" disabled={!asset || pending || !result} onClick={async () => {
        if (analysis && !window.confirm("重新分析会替换当前和声结果及手工修正，继续吗？")) return;
        setBusy(true); setError(""); setMessage("");
        const request = generation.current;
        try { const value = await post<Job>(`/assets/${assetId}/harmony/analyze`, { source }); onJob(value); if (request === generation.current) { setJobId(value.id); markDirty(false); } }
        catch (cause) { if (request === generation.current) setError((cause as Error).message); } finally { if (request === generation.current) setBusy(false); }
      }}>{analysis ? "重新分析歌曲" : "分析歌曲"}</Button>
    </div>
    {!songs.length && <Alert severity="info">先在创作页上传音频、视频或制作链接歌曲，再回到这里分析。</Alert>}
    {error && <Alert severity="error" sx={{ my: 2 }} onClose={() => setError("")}>{error}<Button disabled={pending} onClick={() => { if (!dirty.current || window.confirm("重新载入会放弃未保存的修改，继续吗？")) void load(); }}>重新载入</Button></Alert>}
    {message && <Alert severity="success" sx={{ my: 2 }}>{message}</Alert>}
    {pending && <Stack direction="row" sx={{ gap: 2, alignItems: "center", my: 2 }}><CircularProgress size={20} /><Typography>{job?.stage || "正在读取歌曲…"}</Typography>{jobId && <Button onClick={async () => { try { onJob(await post<Job>(`/jobs/${jobId}/cancel`)); } catch (cause) { setError((cause as Error).message); } }}>取消分析</Button>}</Stack>}
    {result?.source_changed && <Alert severity="warning" sx={{ my: 2 }}>歌曲音轨已变化，请重新分析后再按时间轴练习。</Alert>}
    {analysis && <>
      <div className="panel harmony-song-player">
        <Stack direction="row" sx={{ gap: 1, flexWrap: "wrap", alignItems: "center", mb: 2 }}><Chip label={`${analysis.segments.length} 个和声片段`} /><Chip label={`分析音轨：${analysis.source?.label || "歌曲音轨"}`} />
          <TextField select size="small" label="参考调性" value={analysis.key ? `${analysis.key.root}:${analysis.key.mode}` : "unknown"} disabled={pending || concealed} onChange={(event) => {
            const [root, mode] = event.target.value.split(":");
            setAnalysis({ ...analysis, key: root === "unknown" ? null : { root: Number(root), mode: mode as "major" | "minor", confidence: 1, reviewed: true } }); markDirty(true);
          }} sx={{ minWidth: 170 }}><MenuItem value="unknown">未确定</MenuItem>{noteNames.flatMap((name, root) => [<MenuItem key={`${root}:major`} value={`${root}:major`}>{name} 大调</MenuItem>, <MenuItem key={`${root}:minor`} value={`${root}:minor`}>{name} 小调</MenuItem>])}</TextField>
          <Typography variant="caption" color="text.secondary">调性与和弦是待听审的估计；匹配度不是正确率。</Typography>
        </Stack>
        {analysis.warnings.map((warning, index) => <Typography key={index} variant="body2" color="text.secondary">{warning}</Typography>)}
        <audio ref={audio} aria-label="歌曲和声试听" controls src={audioUrl} preload="metadata" onPlay={() => setPlaying(true)} onPause={() => setPlaying(false)} onLoadedMetadata={(event) => { event.currentTarget.playbackRate = rate; event.currentTarget.preservesPitch = true; const restored = Math.min(restorePosition.current ?? position.current, event.currentTarget.duration); restorePosition.current = null; event.currentTarget.currentTime = restored; setTime(restored); }} onTimeUpdate={(event) => updatePlayback(event.currentTarget)} onSeeked={(event) => updatePlayback(event.currentTarget)} onEnded={() => {
          if (loop && segment && audio.current) { audio.current.currentTime = segment.start; void audio.current.play().catch(() => setError("请点击播放继续循环。")); } else setPlaying(false);
        }} onError={() => setError("歌曲试听音轨无法读取，请检查素材并重新载入。")} />
        {asset && <Waveform assetId={assetId} time={time} onSeek={seek} source="harmony" revision={result?.revision} />}
        {visibleCue && <div className="harmony-lyric-pair" aria-label="和弦与歌词同步视图">
          <div className="harmony-lyric-chords">{analysis.segments.map((item, index) => item.start < visibleCue.end && item.end > visibleCue.start && chordLabel(item) !== "N" ?
            <button key={index} style={{ left: `${Math.max(0, Math.min(95, (item.start - visibleCue.start) / (visibleCue.end - visibleCue.start) * 100))}%` }}
              onClick={() => selectSegment(index)} aria-label={`跳转到 ${chordLabel(item)} 和弦`}>{concealed ? "?" : chordLabel(item)}</button> : null)}</div>
          {visibleCue.singer_id && lyricProject && <div className="harmony-lyric-singer">{singerLabel(visibleCue, lyricProject)}</div>}
          <div className="harmony-lyric-text">{cueText(visibleCue)}</div>
        </div>}
        {lyricProject && !lyricProject.cues.length && <Typography variant="body2" color="text.secondary">为工程添加歌词后，这里会显示和弦与歌词的同步视图。</Typography>}
        <Stack direction="row" sx={{ gap: 2, flexWrap: "wrap", alignItems: "center", mt: 1 }}><Typography>{formatTime(time)} / {formatTime(analysis.duration)}</Typography>
          <TextField select size="small" label="练习速度" value={rate} onChange={(event) => setRate(Number(event.target.value))} sx={{ minWidth: 110 }}>{[.5, .75, 1, 1.25].map((value) => <MenuItem key={value} value={value}>{value}×</MenuItem>)}</TextField>
          <FormControlLabel label="跟随播放" control={<Checkbox disabled={timingDraft} checked={follow} onChange={(_, value) => { setFollow(value); if (value) setLoop(false); }} />} /><FormControlLabel label="隐藏答案听辨" control={<Checkbox disabled={timingDraft} checked={quiz} onChange={(_, value) => setQuiz(value)} />} />
        </Stack>
      </div>
      <div className="panel harmony-timeline-panel"><div className="harmony-timeline-heading"><Typography variant="h6">和弦时间轴</Typography><Stack direction="row" sx={{ gap: 2, alignItems: "center" }}><Typography variant="caption">缩放</Typography><Slider aria-label="和弦时间轴缩放" min={1} max={8} step={1} value={zoom} onChange={(_, value) => setZoom(Number(value))} sx={{ width: 100 }} /></Stack></div>
        <div className="harmony-timeline-scroll"><div style={{ width: `${zoom * 100}%` }}><Chroma analysis={analysis} time={time} onSeek={seek} concealed={quiz} />
          <div className="chord-timeline">{analysis.segments.map((item, index) => <button key={index} className={`${index === selected ? "selected" : ""} ${index === currentIndex ? "playing" : ""} ${item.confidence < .77 && !item.reviewed ? "uncertain" : ""}`} style={{ left: `${item.start / analysis.duration * 100}%`, width: `${(item.end - item.start) / analysis.duration * 100}%` }} aria-label={`${formatTime(item.start)} ${quiz ? "和弦片段" : chordLabel(item)}`} aria-pressed={index === selected} onClick={() => selectSegment(index)} title={`${item.start.toFixed(2)}–${item.end.toFixed(2)} 秒${quiz ? "" : ` · ${chordLabel(item)}`}`}>{quiz ? "?" : chordLabel(item)}</button>)}</div>
          <div className="timeline-scale"><span>0:00</span><span>{formatTime(analysis.duration / 2)}</span><span>{formatTime(analysis.duration)}</span></div>
        </div></div><Typography variant="caption" color="text.secondary">上图显示十二音级的能量。点击和弦定位；斜纹表示匹配偏弱、需要听审的片段。罗马数字按参考调性标注音级。</Typography>
      </div>
      <div className="harmony-workbench"><div className="panel harmony-inspector">
        {segment ? <><Typography variant="overline">片段 {selected + 1} · {segment.start.toFixed(2)}–{segment.end.toFixed(2)} 秒</Typography>
          <Typography variant="h4">{concealed ? "听一听，这是什么和弦？" : `${chordLabel(segment)}${analysis.key ? ` · ${chordRoman(segment, analysis.key)}` : ""}`}</Typography>
          {!concealed && <Typography color="text.secondary">{segment.reviewed ? "手工校正" : `匹配度 ${Math.round(segment.confidence * 100)}%`} · {chordNotes(segment).map((note) => noteNames[note % 12]).join(" · ") || "请结合原曲判断此段和声"}</Typography>}
          <Stack direction="row" sx={{ gap: 1, flexWrap: "wrap", my: 2 }}><Button variant="contained" disabled={result?.source_changed || timingDraft} onClick={() => void playSegment()}>听原曲此段</Button><Button variant={loop ? "contained" : "outlined"} disabled={result?.source_changed || timingDraft} onClick={() => { if (loop) setLoop(false); else void playSegment(true); }}>{loop ? "结束循环" : "循环此段"}</Button><Button onClick={() => { audio.current?.pause(); void synth.current?.suspend(); }}>停止试听</Button></Stack>
          {concealed ? <Stack spacing={2}><Typography variant="body2">先听原曲，再选择根音和性质。揭示的是当前分析结果，可以在听审后修正。</Typography>
            <Stack direction="row" spacing={1}><TextField select fullWidth label="听辨根音" value={answerRoot} onChange={(event) => setAnswerRoot(Number(event.target.value))}>{noteNames.map((name, index) => <MenuItem value={index} key={name}>{name}</MenuItem>)}</TextField><TextField select fullWidth label="听辨性质" value={answerQuality} onChange={(event) => setAnswerQuality(event.target.value)}>{qualities.map(([value, label]) => <MenuItem value={value} key={value}>{label}</MenuItem>)}</TextField></Stack>
            <Button variant="outlined" onClick={() => { setRevealed(true); setAnswerMessage(segment.quality === answerQuality && (answerQuality === "N" || segment.root === answerRoot) ? "与当前分析一致。可以继续听原曲核对。" : `当前参考为 ${chordLabel(segment)}。请对照原曲与和弦示范，必要时修正分析。`); }}>核对参考答案</Button>
          </Stack> : <>
            {answerMessage && <Alert severity="info" sx={{ my: 2 }}>{answerMessage}</Alert>}
            <Stack direction="row" sx={{ gap: 1, flexWrap: "wrap", mb: 2 }}><Button disabled={!chordNotes(segment).length} onClick={() => void audition(chordNotes(segment))}>和弦示范</Button><Button disabled={!chordNotes(segment).length} onClick={() => void audition(chordNotes(segment), true)}>分解示范</Button>{quiz && <Button disabled={timingDraft} onClick={() => { setRevealed(false); setAnswerMessage(""); }}>再次听辨</Button>}</Stack>
            <div className="chord-note-buttons">{noteNames.map((name, index) => <button key={name} className={chordNotes(segment).some((note) => note % 12 === index) ? "active" : ""} onClick={() => void audition([48 + index])} aria-label={`试听音级 ${name}`}>{name}</button>)}</div>
            <fieldset disabled={pending} className="harmony-correction"><legend>校正当前片段</legend>
              <TextField select label="和弦根音" value={segment.root ?? 0} disabled={pending || segment.quality === "N"} onChange={(event) => edit({ root: Number(event.target.value) })}>{noteNames.map((name, index) => <MenuItem value={index} key={name}>{name}</MenuItem>)}</TextField>
              <TextField select label="和弦性质" value={segment.quality} disabled={pending} onChange={(event) => edit({ quality: event.target.value as Segment["quality"], root: event.target.value === "N" ? null : segment.root ?? 0 })}>{qualities.map(([value, label]) => <MenuItem value={value} key={value}>{label}</MenuItem>)}</TextField>
              <TextField type="number" label="开始（秒）" value={startDraft} error={timingDraft && !timingValid} onChange={(event) => { setStartDraft(event.target.value); markDirty(true); setFollow(false); }} slotProps={{ htmlInput: { min: analysis.segments[selected - 1]?.end || 0, max: endValue, step: .01 } }} />
              <TextField type="number" label="结束（秒）" value={endDraft} error={timingDraft && !timingValid} onChange={(event) => { setEndDraft(event.target.value); markDirty(true); setFollow(false); }} slotProps={{ htmlInput: { min: startValue, max: analysis.segments[selected + 1]?.start ?? analysis.duration, step: .01 } }} />
            </fieldset>
            {timingDraft && <Stack spacing={1} sx={{ mt: 1 }}>{!timingValid && <Typography color="error" variant="caption">起止时间需递增、位于歌曲内且不与相邻片段重叠。</Typography>}<Stack direction="row" spacing={1}><Button disabled={pending || !timingValid} onClick={() => edit({ start: startValue, end: endValue })}>应用起止时间</Button><Button disabled={pending} onClick={() => { setStartDraft(String(segment.start)); setEndDraft(String(segment.end)); }}>还原起止时间</Button></Stack></Stack>}
            <Stack direction="row" sx={{ gap: 1, flexWrap: "wrap", my: 1 }}><Button disabled={pending || timingDraft || time <= segment.start + .1 || time >= segment.end - .1} onClick={() => { setAnalysis({ ...analysis, segments: [...analysis.segments.slice(0, selected), { ...segment, end: time, reviewed: true }, { ...segment, start: time, reviewed: true }, ...analysis.segments.slice(selected + 1)] }); markDirty(true); setLoop(false); }}>在播放位置拆分</Button><Button disabled={pending || timingDraft || selected === 0} onClick={() => { const previous = analysis.segments[selected - 1]; setAnalysis({ ...analysis, segments: [...analysis.segments.slice(0, selected - 1), { ...previous, end: segment.end, reviewed: true }, ...analysis.segments.slice(selected + 1)] }); setSelected(selected - 1); setPage(Math.floor((selected - 1) / 40)); markDirty(true); setLoop(false); }}>并入前一和弦</Button></Stack>
            {!!segment.alternatives?.length && <Typography variant="body2" color="text.secondary">其他候选：{segment.alternatives.map((item) => `${chordLabel(item)} ${Math.round(item.confidence * 100)}%`).join(" / ")}</Typography>}
          </>}
        </> : <Typography>在时间轴选择一个和声片段。</Typography>}
      </div><div className="panel harmony-segments"><Typography variant="h6">歌曲进行</Typography>
        <div className="song-segment-list">{visibleSegments.map((item, index) => <button key={page * 40 + index} className={page * 40 + index === selected ? "selected" : ""} onClick={() => selectSegment(page * 40 + index)}><span>{formatTime(item.start)}</span><strong>{quiz ? "?" : chordLabel(item)}</strong><span>{quiz ? "待听辨" : chordRoman(item, analysis.key)}</span><small>{item.reviewed ? "已校正" : item.quality === "N" || item.confidence < .77 ? "待听审" : `${Math.round(item.confidence * 100)}%`}</small></button>)}</div>
        <Stack direction="row" sx={{ justifyContent: "space-between", mt: 1 }}><Button disabled={page === 0} onClick={() => setPage(page - 1)}>上一页</Button><Typography variant="caption">{page + 1} / {Math.max(1, Math.ceil(analysis.segments.length / 40))}</Typography><Button disabled={(page + 1) * 40 >= analysis.segments.length} onClick={() => setPage(page + 1)}>下一页</Button></Stack>
      </div></div>
      <div className="panel harmony-actions"><Stack direction="row" sx={{ gap: 1, flexWrap: "wrap" }}>
        <Button variant="contained" disabled={pending || timingDraft || result?.source_changed} onClick={async () => { setBusy(true); setError(""); const request = generation.current; try { const saved = await api<Result>(`/assets/${assetId}/harmony`, { method: "PUT", body: JSON.stringify({ revision: result?.revision, analysis }) }); if (request === generation.current) { if (saved.revision !== result?.revision) restorePosition.current = position.current; setResult(saved); setAnalysis(saved.analysis || undefined); markDirty(false); setMessage("和声校正已保存。"); } } catch (cause) { if (request === generation.current) setError((cause as Error).message); } finally { if (request === generation.current) setBusy(false); } }}>保存校正</Button>
        <Button disabled={pending || timingDraft} onClick={() => { try { download(new Blob([songHarmonyMidi(analysis.segments, analysis.duration)], { type: "audio/midi" }), "mid"); } catch (cause) { setError((cause as Error).message); } }}>导出歌曲和弦 MIDI</Button>
        <Button disabled={pending || timingDraft} onClick={() => download(new Blob([JSON.stringify(analysis, null, 2)], { type: "application/json" }), "json")}>导出分析 JSON</Button>
        <TextField size="small" type="number" label="功能谱 BPM" value={scoreBpm} sx={{ width: 130 }} slotProps={{ htmlInput: { min: 40, max: 240 } }} onChange={event => setScoreBpm(event.target.value)} />
        <TextField size="small" type="number" label="每小节拍数" value={scoreBeats} sx={{ width: 130 }} slotProps={{ htmlInput: { min: 2, max: 12 } }} onChange={event => setScoreBeats(Number(event.target.value))} />
        <TextField size="small" type="number" label="首小节起点（秒）" value={scoreOffset} sx={{ width: 155 }} slotProps={{ htmlInput: { min: 0, step: .1 } }} onChange={event => setScoreOffset(Number(event.target.value))} />
        <Button disabled={pending || timingDraft || !lyricProject?.cues.length} onClick={() => { try {
          const bars = leadSheetBars(analysis, lyricProject!.cues, Number(scoreBpm), scoreBeats, scoreOffset, lyricProject!.singers);
          download(new Blob([leadSheetSvg(bars)], { type: "image/svg+xml" }), "svg", "score");
        } catch (cause) { setError((cause as Error).message); } }}>导出功能谱 SVG</Button>
        <Button disabled={pending} onClick={() => { if (!dirty.current || window.confirm("重新载入会放弃未保存的校正，继续吗？")) void load(); }}>重新载入</Button>
      </Stack><Typography variant="caption" color="text.secondary">功能谱按填写的 BPM、每小节拍数和起点划分小节；请按原曲核对节拍。MIDI 保留每段的实际起止时间与空白段，便于导入 DAW 对照原曲。</Typography></div>
    </>}
    {!analysis && !pending && result && <div className="panel harmony-empty"><Typography variant="h6">从这首歌的和声开始</Typography><Typography>点击“分析歌曲”生成和弦时间轴。已有伴奏可减少主唱旋律干扰；也可以直接分析原曲。</Typography></div>}
  </section>;
}

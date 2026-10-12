import { useEffect, useMemo, useRef, useState, type CSSProperties } from "react";
import {
  Alert,
  Button,
  Checkbox,
  Chip,
  CircularProgress,
  Collapse,
  Dialog,
  DialogActions,
  DialogContent,
  DialogTitle,
  FormControlLabel,
  IconButton,
  MenuItem,
  Stack,
  TextField,
  Tooltip,
  Typography,
} from "@mui/material";
import {
  AddRounded,
  ArrowBackRounded,
  AutoFixHighRounded,
  DeleteOutlineRounded,
  DownloadRounded,
  FileUploadOutlined,
  RefreshRounded,
  SaveOutlined,
  SearchRounded,
  TuneRounded,
  UndoRounded,
  RedoRounded,
  MyLocationRounded,
  ZoomInRounded,
  ZoomOutRounded,
} from "@mui/icons-material";
import { api, downloadSubtitles, post } from "./api";
import {
  activeCues,
  alignmentHighlight,
  cueText,
  editCue,
  formatTime,
  notation,
  parseLrc,
  singerTimelineColor,
  replaceCue,
  reflowCues,
  roleColors,
  roleLabels,
  singerLabel,
  rolesConflict,
  shiftCues,
  timingWarning,
} from "./lyrics";
import type { Asset, Cue, Job, LyricRole, Project, Settings, Word } from "./types";
import Player from "./Player";
import WordTimingEditor from "./WordTimingEditor";
import { lyricCandidates, normalizeLyricSongTitle, referenceLyrics, visibleLyricLength, wrapLyrics, type LyricCandidate, type LyricSearchResult } from "./lyricSearch";
import { lyricTimelineRows, timelineFollowScrollLeft, timelineScrollLeft, timelineTickStep } from "./timelineView";
import { activeEditorJob } from "./jobs";
import "./lyrics.css";
import DraftRecovery from "./DraftRecovery";
import type { Preflight } from "./capabilities";
import { draftKey, draftMatches, nextReviewIndex, projectEdits, readLocal, rememberSong, rememberView, songView, writeLocal, type WorkspaceTask, type EditActions, type LocalDraft } from "./workspace";

interface Props {
  asset: Asset;
  settings: Settings;
  jobs: Job[];
  onBack: () => void;
  onDirty: (dirty: boolean) => void;
  onJob: (job: Job) => void;
  onActions?: (actions: EditActions) => void;
  preflight?: Preflight;
  initialTask?: WorkspaceTask;
  returnLabel?: string;
  onReturn?: () => void;
  returning?: boolean;
}

export default function Editor({
  asset,
  settings,
  jobs,
  onBack,
  onDirty,
  onJob,
  onActions,
  preflight,
  initialTask, returnLabel, onReturn, returning,
}: Props) {
  const [project, setProject] = useState<Project | null>(null);
  const [dirty, setDirty] = useState(false);
  const [selected, setSelected] = useState(0);
  const [draft, setDraft] = useState<{ text: string; start: number; end: number; role: LyricRole; singer_id?: string; words?: Word[]; timing_blocks?: Word[] }>({ text: "", start: 0, end: 0, role: "lead" });
  const initialContext = useRef(songView(asset.id, "lyrics"));
  const [time, setTime] = useState(initialContext.current.time);
  const position = useRef(initialContext.current.time);
  const generation = useRef(0);
  const saving = useRef(false);
  const [recovery, setRecovery] = useState<LocalDraft<{ edit: Partial<Project>; input: typeof draft; selected: number }>>();
  const [draftStored, setDraftStored] = useState(false);
  const localKey = draftKey(asset.id, "lyrics");
  const [seek, setSeek] = useState<{ time: number; key: number }>();
  const [busy, setBusy] = useState("");
  const [message, setMessage] = useState("");
  const [error, setError] = useState("");
  const [importOpen, setImportOpen] = useState(initialTask === "import");
  const [importText, setImportText] = useState("");
  const [confirmImportOpen, setConfirmImportOpen] = useState(false);
  const [trustMaster, setTrustMaster] = useState(false);
  const [alignTrusted, setAlignTrusted] = useState(false);
  const [lineLimit, setLineLimit] = useState(12);
  const [reflowText, setReflowText] = useState<string | null>(null);
  const [song, setSong] = useState(() => normalizeLyricSongTitle(asset.title));
  const [artist, setArtist] = useState("");
  const [version, setVersion] = useState("");
  const [candidates, setCandidates] = useState<LyricCandidate[]>([]);
  const [chosenCandidate, setChosenCandidate] = useState<number | null>(null);
  const [searchResult, setSearchResult] = useState<LyricSearchResult | null>(null);
  const [searchWarningClearedFor, setSearchWarningClearedFor] = useState("");
  const [alignScope, setAlignScope] = useState("all");
  const [singerMode, setSingerMode] = useState<"gender" | "voices" | "references">(settings.singer_mode === "voices" ? "voices" : "gender");
  const [downloadFormat, setDownloadFormat] = useState<"srt" | "lrc" | "ass">(
    "ass",
  );
  const [sources, setSources] = useState<{ title: string; url: string }[]>([]);
  const [fonts, setFonts] = useState<string[]>([]);
  const [filter, setFilter] = useState(initialTask === "lyrics-review" ? "review" : initialTask === "align" ? "uncertain" : "all");
  const [offset, setOffset] = useState(0.1);
  const [shiftScope, setShiftScope] = useState("selected");
  const [timelineZoom, setTimelineZoom] = useState(initialContext.current.zoom || 1);
  const [expandedTimelineRoles, setExpandedTimelineRoles] = useState<string[]>([]);
  const file = useRef<HTMLInputElement>(null);
  const timelineScroll = useRef<HTMLDivElement>(null);
  const timelineFollowPausedUntil = useRef(0);
  const editorGrid = useRef<HTMLFieldSetElement>(null);
  const [previewHeight, setPreviewHeight] = useState(0);
  const undoStack = useRef<Project[]>([]);
  const redoStack = useRef<Project[]>([]);
  const loadedSingerJob = useRef<string | null>(null);
  const cue = project?.cues[selected];
  const reflowPreview = useMemo(() => {
    if (!project || reflowText === null) return null;
    try { return { value: reflowCues(project, reflowText), error: "" }; }
    catch (cause) { return { value: null, error: (cause as Error).message }; }
  }, [project, reflowText]);
  const timelineRows = useMemo(() => project ? lyricTimelineRows(project, expandedTimelineRoles) : [], [project, expandedTimelineRoles]);
  const activeJob = activeEditorJob(jobs, asset.id);
  const locked = !!busy || !!activeJob || !!returning;
  const aligning = busy === "align" || activeJob?.operation === "align";
  const recognizing = busy === "singers" || activeJob?.operation === "singers";
  const pending =
    !!cue &&
    (draft.text !== notation(cue) ||
      draft.start !== cue.start ||
      draft.end !== cue.end || draft.role !== (cue.role || "lead") || draft.singer_id !== cue.singer_id || JSON.stringify(draft.words) !== JSON.stringify(cue.words) || JSON.stringify(draft.timing_blocks) !== JSON.stringify(cue.timing_blocks));

  const focusTimelineAt = (position: number) => {
    const view = timelineScroll.current;
    if (!view || !project) return;
    timelineFollowPausedUntil.current = 0;
    view.scrollLeft = timelineScrollLeft(project.duration, position, view.clientWidth, view.scrollWidth);
  };
  const focusTimeline = () => focusTimelineAt(time);
  useEffect(() => {
    const frame = window.requestAnimationFrame(focusTimeline);
    return () => window.cancelAnimationFrame(frame);
  }, [timelineZoom, project?.duration, asset.id]);
  useEffect(() => {
    const view = timelineScroll.current;
    if (!view || !project || Date.now() < timelineFollowPausedUntil.current) return;
    view.scrollLeft = timelineFollowScrollLeft(project.duration, time, view.clientWidth, view.scrollWidth, view.scrollLeft);
  }, [time, timelineZoom, project?.duration, asset.id]);

  useEffect(() => {
    void api<{ families: string[] }>("/fonts").then(result => setFonts(result.families)).catch(() => setFonts([]));
  }, []);

  useEffect(() => {
    onDirty(dirty || pending);
  }, [dirty, pending, onDirty]);
  useEffect(() => {
    const handler = (event: BeforeUnloadEvent) => {
      if (dirty || pending) event.preventDefault();
    };
    window.addEventListener("beforeunload", handler);
    return () => window.removeEventListener("beforeunload", handler);
  }, [dirty, pending]);

  const pick = (value: Project, index: number) => {
    const next = value.cues[index];
    setSelected(index);
    setDraft(
      next
        ? { text: notation(next), start: next.start, end: next.end, role: next.role || "lead", singer_id: next.singer_id, words: next.words?.map(word => ({ ...word })), timing_blocks: next.timing_blocks?.map(block => ({ ...block })) }
        : { text: "", start: 0, end: 0, role: "lead" },
    );
  };
  const load = async () => {
    if (
      (dirty || pending) &&
      !window.confirm("重新加载会放弃当前未保存的修改，继续吗？")
    )
      return;
    const request = ++generation.current;
    setBusy("load");
    setError("");
    try {
      const value = await api<Project>(`/assets/${asset.id}/project`);
      if (request !== generation.current) return;
      setProject(value);
      setRecovery(readLocal(localKey));
      const reference = value.reference as LyricSearchResult | undefined;
      setAlignTrusted(value.reference?.reviewed === true);
      if (reference?.sources) setSources(reference.sources);
      const defaultSong = normalizeLyricSongTitle(asset.title);
      setSong(current => !current.trim() || current === asset.title || current === defaultSong ? reference?.song || defaultSong : current);
      if (reference?.artist) setArtist(reference.artist);
      if (value.lyrics_search) {
        setImportOpen(true);
        setSearchResult({ text: "", status: (value.lyrics_search as { status: string }).status,
          sources: reference?.sources || [] });
      }
      const history = readLocal<LocalDraft<{ undo: Partial<Project>[]; redo: Partial<Project>[] }>>(`${localKey}:history`);
      const matching = history && draftMatches(history, value.revision || "", value.source_fingerprint as string | undefined);
      undoStack.current = matching ? history.value.undo.map(edit => ({ ...value, ...edit })) : [];
      redoStack.current = matching ? history.value.redo.map(edit => ({ ...value, ...edit })) : [];
      setDirty(false);
      const selectedTime = songView(asset.id, "lyrics").selectedTime ?? position.current;
      const firstReview = initialTask === "lyrics-review" ? value.cues.findIndex(cue => !cue.reviewed)
        : initialTask === "align" ? value.cues.findIndex(cue => ["时间待打点", "对齐待试听", "逐字待校"].includes(timingWarning(cue))) : -1;
      pick(value, firstReview >= 0 ? firstReview : Math.max(0, value.cues.findIndex(cue => cue.start <= selectedTime && selectedTime < cue.end)));
      setSeek({ time: position.current, key: Date.now() });
    } catch (cause) {
      if (request === generation.current) setError((cause as Error).message);
    } finally {
      if (request === generation.current) setBusy("");
    }
  };
  useEffect(() => setSong(normalizeLyricSongTitle(asset.title)), [asset.id]);
  useEffect(() => {
    loadedSingerJob.current = jobs.find(job => job.asset_id === asset.id && ["singers", "align", "separate", "stem", "lyrics"].includes(job.operation || "") && job.status === "completed")?.id || null;
    void load();
    return () => { generation.current++; rememberSong(asset.id, { time: position.current }, true); };
  }, [asset.id]);
  const completedSingerJob = jobs.find(job => job.asset_id === asset.id && ["singers", "align", "separate", "stem", "lyrics"].includes(job.operation || "") && job.status === "completed")?.id;
  useEffect(() => {
    if (!completedSingerJob || completedSingerJob === loadedSingerJob.current) return;
    if (dirty || pending || editorGrid.current?.contains(document.activeElement) && document.activeElement?.matches("input, textarea")) {
      setMessage("任务结果已就绪，请保存或保留草稿后重新载入。"); return;
    }
    loadedSingerJob.current = completedSingerJob;
    void load();
  }, [completedSingerJob, dirty, pending]);

  const change = (value: Project) => {
    if (project) undoStack.current = [...undoStack.current.slice(-49), project];
    redoStack.current = [];
    setProject(value);
    setDirty(true);
    setMessage("");
  };
  const restore = (redo = false) => {
    if (!project) return;
    if (pending) {
      pick(project, selected);
      return;
    }
    const source = redo ? redoStack : undoStack;
    const target = redo ? undoStack : redoStack;
    const previous = source.current.pop();
    if (!previous) return;
    target.current.push(project);
    const value: Project = { ...previous, revision: project.revision, cues: previous.cues.map(cue =>
      cue.words?.length && !project.cues.some(current => current.start === cue.start && current.end === cue.end
        && cueText(current) === cueText(cue) && JSON.stringify(current.words) === JSON.stringify(cue.words))
        ? { ...cue, word_timing_source: "manual" } : cue) };
    setProject(value);
    setDirty(true);
    pick(value, Math.max(0, Math.min(selected, value.cues.length - 1)));
  };
  const applied = (): { value: Project; index: number } => {
    if (!project) throw new Error("工程尚未加载。");
    if (!cue || !pending) return { value: project, index: selected };
    const cues = [...project.cues];
    cues[selected] = { ...editCue(cue, draft.text, draft.start, draft.end), role: draft.role };
    if (draft.role !== (cue.role || "lead") || draft.singer_id !== cue.singer_id) {
      cues[selected].role_source = "manual";
      delete cues[selected].role_score;
      delete cues[selected].singer_score;
      if (draft.singer_id) cues[selected].singer_id = draft.singer_id;
      else delete cues[selected].singer_id;
    }
    if (JSON.stringify(draft.words) !== JSON.stringify(cue.words) || JSON.stringify(draft.timing_blocks) !== JSON.stringify(cue.timing_blocks)) {
      if (draft.words?.length) {
        cues[selected].words = draft.words.map(word => ({ ...word }));
        cues[selected].word_timing_source = "manual";
      } else {
        delete cues[selected].words;
        delete cues[selected].word_timing_source;
      }
      if (draft.timing_blocks) cues[selected].timing_blocks = draft.timing_blocks.map(block => ({ ...block }));
      else delete cues[selected].timing_blocks;
      delete cues[selected].alignment;
    }
    const value = replaceCue(project, selected, cues[selected]);
    if (draft.singer_id && !value.value.singers?.[draft.singer_id]) {
      const [gender, number] = draft.singer_id.split("-");
      value.value.singers = { ...value.value.singers, [draft.singer_id]: { display_name: `${gender === "male" ? "男声" : "女声"} ${number}` } };
    }
    return value;
  };
  const apply = () => {
    try {
      const { value, index } = applied();
      change(value);
      pick(value, index);
      setError("");
    } catch (cause) {
      setError((cause as Error).message);
    }
  };
  const shift = () => {
    try {
      const { value, index } = applied();
      const indices = value.cues.map((_, i) => i).filter(i => shiftScope === "all" || (shiftScope === "after" ? i >= index : i === index));
      const moved = shiftCues(value, indices, offset);
      change(moved);
      const original = value.cues[index];
      const movedIndex = original ? moved.cues.findIndex(item => item.start === Math.round((original.start + offset) * 1000) / 1000 && item.role === original.role && cueText(item) === cueText(original)) : 0;
      pick(moved, Math.max(0, movedIndex));
      setError("");
    } catch (cause) { setError((cause as Error).message); }
  };
  const select = (index: number) => {
    try {
      const target = project?.cues[index];
      if (!target) return;
      const { value, index: appliedIndex } = applied();
      const nextIndex = target === cue ? appliedIndex : value.cues.indexOf(target);
      if (nextIndex < 0) return;
      if (pending) change(value);
      pick(value, nextIndex);
      setSeek({ time: value.cues[nextIndex].start, key: Date.now() });
      window.requestAnimationFrame(() => focusTimelineAt(value.cues[nextIndex].start));
      setError("");
    } catch (cause) {
      setError((cause as Error).message);
    }
  };
  const confirmReview = () => {
    try {
      const { value, index } = applied();
      const reviewed = { ...value, cues: value.cues.map((item, i) => i === index ? { ...item, reviewed: true } : item) };
      const next = nextReviewIndex(reviewed.cues, index);
      change(reviewed); pick(reviewed, next >= 0 ? next : index); setError("");
      if (next >= 0) { setSeek({ time: reviewed.cues[next].start, key: Date.now() }); window.requestAnimationFrame(() => focusTimelineAt(reviewed.cues[next].start)); }
      else setMessage("歌词复核完成；时间待校提示仍需按实际试听处理。");
    } catch (cause) { setError((cause as Error).message); }
  };
  const save = async (): Promise<{ value: Project; index: number }> => {
    if (saving.current || locked) throw new Error("请等待当前操作完成。");
    const { value, index } = applied();
    if (!dirty && !pending) return { value, index };
    if (pending) { change(value); pick(value, index); }
    saving.current = true;
    let saved: Project;
    try {
      saved = await api<Project>(`/assets/${asset.id}/edits`, { method: "PUT", body: JSON.stringify(projectEdits(value)) });
    } finally { saving.current = false; }
    storeHistory(saved.revision || "");
    writeLocal(localKey, undefined); setRecovery(undefined);
    setProject(saved);
    setDirty(false);
    pick(saved, Math.min(index, Math.max(0, saved.cues.length - 1)));
    setMessage("歌词工程已保存");
    return { value: saved, index };
  };
  useEffect(() => {
    if (!project) return;
    position.current = time;
    rememberSong(asset.id, { time });
    rememberView(asset.id, "lyrics", { selectedTime: cue?.start, zoom: timelineZoom });
  }, [time, selected, timelineZoom]);
  const storeHistory = (revision: string) => writeLocal(`${localKey}:history`, { revision, fingerprint: project?.source_fingerprint, value: { undo: undoStack.current.map(projectEdits), redo: redoStack.current.map(projectEdits) }, savedAt: Date.now() });
  useEffect(() => {
    if (!project) return;
    storeHistory(project.revision || "");
    if ((dirty || pending) && !recovery) setDraftStored(writeLocal(localKey, { revision: project.revision, fingerprint: project.source_fingerprint, value: { edit: projectEdits(project), input: draft, selected }, savedAt: Date.now() }));
  }, [project, dirty, draft, selected, recovery]);
  useEffect(() => { onActions?.({ save, discard: () => { writeLocal(localKey, undefined); writeLocal(`${localKey}:history`, undefined); undoStack.current = []; redoStack.current = []; setDirty(false); } }); });
  const action = async (name: string, fn: () => Promise<unknown>) => {
    setBusy(name);
    setError("");
    try {
      await fn();
    } catch (cause) {
      setError((cause as Error).message);
    } finally {
      setBusy("");
    }
  };
  const searchLyrics = (querySong: string, queryArtist: string, queryVersion: string) =>
    action("search", async () => {
      setSong(querySong); setArtist(queryArtist); setVersion(queryVersion);
      const result = await post<LyricSearchResult>("/lyrics/search", {
        song: querySong, artist: queryArtist, version: queryVersion,
      });
      setSearchWarningClearedFor(asset.id);
      const editions = lyricCandidates(result);
      setSearchResult(result);
      setCandidates(editions);
      setChosenCandidate(null);
      setImportText(editions.length ? "" : referenceLyrics(result));
      setSources(result.sources || []);
      if (editions.length) setMessage(`找到 ${editions.length} 个歌词候选，请核对歌手、版本和来源后选择。`);
      else if (result.status === "lyrics_found") setMessage("服务返回了单份歌词，请核对下方来源与演唱版本后应用。");
      else if (result.sources?.length) setMessage("已找到检索来源，但尚未形成可确认的歌词候选；请打开来源核对后手动粘贴。");
      else setMessage("尚未找到可用歌词，请补充歌手或演唱版本，也可手动粘贴母本。");
    });
  const alignImportedWhenReady = async (value: Project) => {
    const available = await api<{ models: { id: string; installed: boolean }[]; dependencies: Record<string, boolean> }>("/capabilities").catch(() => null);
    const model = typeof value.transcription_model === "string" ? value.transcription_model : settings.model;
    if (!available?.dependencies.alignment || !available.models.some(item => item.id === model && item.installed)) return false;
    onJob(await post<Job>(`/assets/${asset.id}/align`, { cached_only: true }));
    return true;
  };
  const importLyrics = () =>
    action("import", async () => {
      if (!project) return;
      if (!importText.trim()) throw new Error("请先粘贴或打开歌词。");
      const candidate = chosenCandidate === null ? null : candidates[chosenCandidate];
      const provenance = candidate || (searchResult?.status === "lyrics_found" && !candidates.length ? searchResult : null);
      const reference = provenance ? { ...provenance, retrieved_text: provenance.text, provider: searchResult?.provider || "search", retrieved_at: searchResult?.retrieved_at || "", text: importText, reviewed: trustMaster } : { text: importText, sources: [], status: "lyrics_found", reviewed: trustMaster };
      if (/\[\d+:\d/.test(importText)) {
        const value = {
          ...project,
          cues: parseLrc(importText, project.duration).map(cue => ({ ...cue, reviewed: trustMaster })),
          reference,
          lyrics_search: undefined,
        };
        change(value);
        pick(value, 0);
        setMessage("LRC 已导入，可调整行时间并保存。");
      } else {
        await save();
        const value = await post<Project>(`/assets/${asset.id}/lyrics`, {
          text: importText,
          reference,
          trust_master: trustMaster,
        });
        setProject(value);
        setDirty(false);
        pick(value, 0);
        let queued = false;
        try { queued = await alignImportedWhenReady(value); }
        catch (cause) { setError(`歌词已导入，但自动对齐未启动：${(cause as Error).message}`); }
        setMessage(queued ? "歌词已导入，音频对齐已加入任务；完成后重新加载查看。" : "歌词已导入，当前行时间待对齐；准备好本地模型后可点击“音频对齐”。");
      }
      setImportOpen(false);
      setAlignTrusted(trustMaster);
      setConfirmImportOpen(false);
    });

  useEffect(() => {
    const preview = editorGrid.current?.querySelector(".player");
    if (!preview || typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver(() => setPreviewHeight(preview.getBoundingClientRect().height));
    observer.observe(preview);
    return () => observer.disconnect();
  }, [asset.id, Boolean(project)]);

  if (!project)
    return (
      <Stack spacing={3}>
        <Button
          onClick={onBack}
          startIcon={<ArrowBackRounded />}
          sx={{ alignSelf: "flex-start" }}
        >
          返回资源库
        </Button>
        {error ? (
          <Alert
            severity="error"
            action={<Button onClick={() => void load()}>重试</Button>}
          >
            {error}
          </Alert>
        ) : (
          <div className="loading">
            <CircularProgress />
            <Typography>正在打开歌词工作台…</Typography>
          </div>
        )}
      </Stack>
    );
  const timed = project.cues.filter((item) => item.words?.length).length;
  const provisional = project.cues.filter((item) => (item.alignment as { estimated?: boolean } | undefined)?.estimated).length;
  const lyricsSearchIssue = project.lyrics_search as { status: string; message: string } | undefined;
  const current = activeCues(project.cues, time - settings.lyric_offset);
  const timelineDuration = Math.max(1, project.duration);
  const tickStep = timelineTickStep(timelineDuration, timelineZoom);
  const style = project.subtitle_style || {
    mode: "static" as const,
    layout: "ktv" as const,
    font_size: 48,
    color: "#FFD54F",
    bottom: 110,
    next_line: false,
    countdown: false,
    font_family: "",
  };
  return (
    <section className="editor page-enter" onKeyDown={event => {
      if (locked || reflowText !== null) return;
      if (event.altKey && (event.key === "ArrowDown" || event.key === "ArrowUp")) {
        event.preventDefault();
        const index = Math.max(0, Math.min(project.cues.length - 1, selected + (event.key === "ArrowDown" ? 1 : -1)));
        if (project.cues[index]) select(index);
      }
      if (event.ctrlKey && event.key === "Enter") { event.preventDefault(); apply(); }
    }}>
      {recovery && <DraftRecovery draft={recovery} matches={draftMatches(recovery, project.revision || "", project.source_fingerprint as string | undefined)} onDiscard={() => { writeLocal(localKey, undefined); undoStack.current = []; redoStack.current = []; writeLocal(`${localKey}:history`, undefined); setRecovery(undefined); }} onRestore={() => { const value = { ...project, ...recovery.value.edit }; change(value); setSelected(Math.min(recovery.value.selected, value.cues.length - 1)); setDraft(recovery.value.input); setRecovery(undefined); }} />}
      {(dirty || pending) && <Typography role="status">{draftStored ? "未提交 · 已存本机草稿" : "未保存 · 本机草稿暂不可用"}</Typography>}
      {completedSingerJob && completedSingerJob !== loadedSingerJob.current && (dirty || pending) && <Alert severity="info">任务结果已就绪。保留或保存草稿后重新载入查看。</Alert>}
      <div className="section-heading">
        <Stack direction="row" spacing={1} sx={{ alignItems: "center" }}>
          <IconButton aria-label="返回资源库" onClick={onBack}>
            <ArrowBackRounded />
          </IconButton>
          <div>
            <Typography variant="h5">{asset.title}</Typography>
            <Typography variant="body2" color="text.secondary">
              歌词工作台 · {project.cues.length} 行歌词 · {timed}{" "}
              行带逐字时间
            </Typography>
          </div>
        </Stack>
        <Stack direction="row" spacing={1}>
          {onReturn && <Button disabled={locked || returning} onClick={onReturn}>{returnLabel}</Button>}
          <Button
            startIcon={<RefreshRounded />}
            onClick={() => void load()}
            disabled={locked}
          >
            重新加载
          </Button>
          <Button
            variant="outlined"
            startIcon={<SaveOutlined />}
            disabled={locked || (!dirty && !pending)}
            onClick={() => void action("save", save)}
          >
            保存{dirty || pending ? "修改" : ""}
          </Button>
          <Tooltip title="撤销">
            <span>
              <IconButton
                aria-label="撤销歌词修改"
                disabled={locked || (!pending && !undoStack.current.length)}
                onClick={() => restore()}
              >
                <UndoRounded />
              </IconButton>
            </span>
          </Tooltip>
          <Tooltip title="重做">
            <span>
              <IconButton
                aria-label="重做歌词修改"
                disabled={locked || pending || !redoStack.current.length}
                onClick={() => restore(true)}
              >
                <RedoRounded />
              </IconButton>
            </span>
          </Tooltip>
          <Button
            variant="contained"
            startIcon={<DownloadRounded />}
            disabled={
              locked ||
              !project.cues.length
            }
            onClick={() =>
              void action("export", async () => {
                await save();
                onJob(await post<Job>(`/assets/${asset.id}/export`));
                setMessage("导出已加入任务。完成后可在资源库播放或投屏。");
              })
            }
          >
            导出成片
          </Button>
        </Stack>
      </div>
      {error && (
        <Alert severity="error" onClose={() => setError("")}>
          {error}
        </Alert>
      )}
      {message && (
        <Alert severity="success" onClose={() => setMessage("")}>
          {message}
        </Alert>
      )}
      {!!lyricsSearchIssue && searchWarningClearedFor !== asset.id && <Alert severity="warning" sx={{ mb: 2 }}>
        {lyricsSearchIssue.status === "error" ? "上次在线搜索未完成。可重试搜索或导入歌词母本。" : lyricsSearchIssue.message}
        <Button size="small" disabled={locked} onClick={() => {
          setImportOpen(true);
          if (lyricsSearchIssue.status === "error") void searchLyrics(normalizeLyricSongTitle(song || asset.title), artist, version);
        }}>{lyricsSearchIssue.status === "error" ? "重试搜索" : "查找歌词"}</Button>
      </Alert>}
      {provisional > 0 && <Alert severity="warning" sx={{ mb: 2 }}>
        {provisional} 行歌词未匹配到可靠音频，已在歌词列表和总览中描边标记；请试听核对并重新对齐这些行。
      </Alert>}
      <fieldset className="editor-grid" disabled={locked} ref={editorGrid}
        style={{ "--editor-preview-height": previewHeight ? `${previewHeight}px` : undefined } as CSSProperties}>
        <div className="editor-preview">
          <Player
            asset={asset}
            project={project}
            settings={settings}
            seek={seek}
            onTime={setTime}
            compact
            splitMixer
          />
          <div className="panel editor-tools">
            <Stack direction="row" className="editor-tools-toolbar" sx={{ flexWrap: "wrap", gap: 1 }}>
              <Button
                startIcon={<FileUploadOutlined />}
                onClick={() => setImportOpen(!importOpen)}
              >
                导入 / 查找歌词
              </Button>
              <Button
                startIcon={aligning ? <CircularProgress size={18} color="inherit" /> : <AutoFixHighRounded />}
                aria-busy={aligning}
                disabled={locked || !project.cues.length}
                onClick={() =>
                  void action("align", async () => {
                    const generator = project.generator as { model?: string } | undefined;
                    const model = typeof project.transcription_model === "string" ? project.transcription_model : generator?.model || "turbo";
                    if (preflight && !await preflight([{ id: "align", model_id: model }], { label: "对齐歌词", assetId: asset.id, revision: project.revision })) return;
                    const { value: saved, index } = await save();
                    const options = alignScope === "current" ? { indices: [index] } : alignScope === "role" ? { role: saved.cues[index]?.role || "lead" } : alignScope === "uncertain" ? { indices: saved.cues.flatMap((item, i) => ["时间待打点", "对齐待试听", "逐字待校"].includes(timingWarning(item)) ? [i] : []) } : {};
                    if ("indices" in options && !options.indices?.length) throw new Error("当前范围没有待对齐歌词。");
                    onJob(await post<Job>(`/assets/${asset.id}/align`, { ...options, trust_master: alignTrusted }));
                    setMessage(
                      "音频对齐已加入任务；完成后会在草稿安全时更新，新的编辑会保留。",
                    );
                  })
                }
              >
                {aligning ? (busy === "align" ? "正在提交对齐…" : "音频对齐中…") : "音频对齐"}
              </Button>
            </Stack>
            <Collapse in={importOpen}>
              <Stack spacing={2} sx={{ mt: 2 }}>
                <Stack direction="row" sx={{ gap: 1 }}>
                  <TextField
                    size="small"
                    label="歌名"
                    value={song}
                    onChange={(event) => setSong(event.target.value)}
                    fullWidth
                  />
                  <TextField
                    size="small"
                    label="歌手（可选）"
                    value={artist}
                    onChange={(event) => setArtist(event.target.value)}
                    fullWidth
                  />
                  <Button
                    aria-label="搜索歌词"
                    disabled={locked || !song.trim()}
                    onClick={() => void searchLyrics(song, artist, version)}
                  >
                    <SearchRounded />
                  </Button>
                </Stack>
                <TextField size="small" label="演唱版本（可选）" value={version} onChange={event => setVersion(event.target.value)} placeholder="如 Live 2024、TV size、录音室版、翻唱歌手" />
                {candidates.map((candidate, index) => <div className="lyric-candidate" key={index}>
                  <Button variant={chosenCandidate === index ? "contained" : "outlined"} onClick={() => { setChosenCandidate(index); setImportText(candidate.text); setSources(candidate.sources); }}>
                    {chosenCandidate === index ? "已选择 · " : "选择 · "}{candidate.song}{candidate.artist ? ` · ${candidate.artist}` : " · 歌手待核"}{candidate.version ? ` · ${candidate.version}` : " · 版本待核"}
                  </Button>
                  <Typography variant="caption" component="p" color={Object.values(candidate.matches || {}).includes("different") ? "warning.main" : "text.secondary"}>
                    {Object.values(candidate.matches || {}).includes("different") ? "候选元数据与搜索条件存在差异，请先核对来源。" : "来源与演唱版本仍需试听核验。"}
                  </Typography>
                  <Typography variant="body2" sx={{ whiteSpace: "pre-line" }}>{candidate.text.split("\n").slice(0, 3).join("\n")}</Typography>
                  {candidate.sources.map((source, i) => /^https?:\/\//.test(source.url) && <a key={i} href={source.url} target="_blank" rel="noreferrer">{source.title}</a>)}
                </div>)}
                <TextField
                  multiline
                  minRows={5}
                  maxRows={12}
                  label="歌词母本 / LRC"
                  value={importText}
                  onChange={(event) => setImportText(event.target.value)}
                  placeholder="每行一句歌词，或粘贴带时间标签的 LRC"
                />
                <Stack direction="row" sx={{ alignItems: "center", gap: 1, flexWrap: "wrap" }}>
                  <TextField size="small" type="number" label="每句最多字数" value={lineLimit} sx={{ width: 140 }}
                    slotProps={{ htmlInput: { min: 6, max: 80 } }} onChange={event => setLineLimit(Number(event.target.value))} />
                  <Button variant="outlined" disabled={!importText.trim() || /\[\d+:\d/.test(importText)} onClick={() => {
                    try { setImportText(wrapLyrics(importText, lineLimit)); setError(""); }
                    catch (cause) { setError((cause as Error).message); }
                  }}>一键换行</Button>
                  <Typography variant="caption" color="text.secondary">{importText.split(/\r?\n/).filter(Boolean).length} 行 · {importText.split(/\r?\n/).filter(line => visibleLyricLength(line) > lineLimit).length} 行超长</Typography>
                </Stack>
                {importText.trim() && !/\[\d+:\d/.test(importText) && <div className="lyric-wrap-preview" aria-label="歌词长度预览">
                  {importText.split(/\r?\n/).filter(Boolean).slice(0, 24).map((line, index) => <div key={index} className={visibleLyricLength(line) > lineLimit ? "too-long" : ""}>
                    <span>{index + 1} · {visibleLyricLength(line)} 字</span>{line}
                  </div>)}
                </div>}
                {/\[\d+:\d/.test(importText) && <Typography variant="caption" color="text.secondary">LRC 的时间标签与每行绑定；导入后可使用“重新分句”调整句子长度。</Typography>}
                {searchResult && searchResult.status !== "lyrics_found" && <Alert severity="warning">{searchResult.status === "error" ? "自动搜索未完成。请简化歌名重试，或直接粘贴歌词母本。" : "没有找到可直接使用的歌词。可核对以下相关来源，或调整歌名、歌手、版本重新搜索。"}</Alert>}
                {searchResult && searchResult.status !== "lyrics_found" && <Stack direction="row" sx={{ gap: 1, flexWrap: "wrap", alignItems: "center" }}>
                  <Typography variant="caption">{searchResult.status === "error" ? "重试搜索" : "关联搜索"}</Typography>
                  <Button size="small" variant="outlined" disabled={locked} onClick={() => void searchLyrics(song, "", "")}>仅按歌名重搜</Button>
                  <Button size="small" variant="outlined" disabled={locked} onClick={() => void searchLyrics(asset.title, "", "")}>按视频标题重搜</Button>
                </Stack>}
                {sources.map(
                  (source, i) =>
                    /^https?:\/\//.test(source.url) && (
                      <a
                        key={i}
                        href={source.url}
                        target="_blank"
                        rel="noreferrer"
                      >
                        {source.title}
                      </a>
                    ),
                )}
                <Typography variant="caption" color="text.secondary">
                  纯文本导入后运行音频对齐。LRC
                  保留行时间；逐词高亮使用对齐或手工校准的时间。
                </Typography>
                <FormControlLabel control={<Checkbox checked={trustMaster} onChange={(_, checked) => setTrustMaster(checked)} />}
                  label="信任母本，一键审批" />
                <Stack direction="row" sx={{ gap: 1 }}>
                  <Button
                    variant="outlined"
                    onClick={() => file.current?.click()}
                  >
                    打开 TXT / LRC
                  </Button>
                  <Button
                    variant="contained"
                    disabled={locked || !importText.trim()}
                    onClick={() => project.cues.length ? setConfirmImportOpen(true) : void importLyrics()}
                  >
                    应用歌词
                  </Button>
                </Stack>
                <input
                  ref={file}
                  hidden
                  type="file"
                  accept=".txt,.lrc,text/plain"
                  onChange={async (event) => {
                    const value = event.target.files?.[0];
                    if (value) {
                      if (value.size > 100000)
                        setError("歌词文件最多 100 KB。");
                      else { setImportText(await value.text()); setChosenCandidate(null); setSources([]); setSearchResult(null); }
                    }
                    event.target.value = "";
                  }}
                />
              </Stack>
            </Collapse>
            <div className="editor-tool-options">
              <details><summary>对齐与分句 · {({ all: "全曲", current: "当前行", role: "当前角色", uncertain: "待校准" } as Record<string, string>)[alignScope]}</summary>
                <Stack spacing={1} sx={{ mt: 2 }}>
              <TextField select size="small" label="对齐范围" value={alignScope} onChange={event => setAlignScope(event.target.value)} sx={{ minWidth: 135 }}>
                <MenuItem value="all">全曲按角色</MenuItem><MenuItem value="current">当前行附近</MenuItem><MenuItem value="role">当前角色全部</MenuItem><MenuItem value="uncertain">待打点 / 待试听</MenuItem>
              </TextField>
              <Button startIcon={<TuneRounded />} disabled={locked || !project.cues.length} onClick={() => {
                try {
                  const { value, index } = applied();
                  if (pending) { change(value); pick(value, index); }
                  setReflowText(value.cues.map(notation).join("\n"));
                  setError("");
                } catch (cause) { setError((cause as Error).message); }
              }}>重新分句</Button>
            <FormControlLabel control={<Checkbox checked={alignTrusted} disabled={locked}
              onChange={(_, checked) => setAlignTrusted(checked)} />} label="歌词已核对，本次使用宽松对齐" />
            <Typography variant="caption" component="p" color="text.secondary">仅用于本次对齐范围；低置信度和逐字待校结果仍保留试听提示。</Typography>
                </Stack>
              </details>
              <details><summary>角色识别与分离</summary>
                <div className="singer-analysis-panel" id="singer-analysis-panel">
                  <TextField select size="small" label="角色识别模型" value={singerMode} disabled={locked} onChange={event => setSingerMode(event.target.value as typeof singerMode)} sx={{ minWidth: 190 }}>
                    <MenuItem value="gender">BS-Roformer · 男声 / 女声</MenuItem><MenuItem value="voices">BS-Roformer + 音色聚类 · 多角色</MenuItem><MenuItem value="references">Sony BYOL · 多参考身份匹配</MenuItem>
                  </TextField>
                  <Typography variant="caption" color="text.secondary">{singerMode === "references" ? "请准备完整人声音轨和工程 singer-references/library.json；每位身份需至少两个已确认的独唱参考，阈值需用独立样本校准。" : "多人分析标记歌词中的演唱者时段，可在音轨面板展开男声或女声，调整各角色。"}</Typography>
                </div>
              <Button startIcon={recognizing ? <CircularProgress size={18} color="inherit" /> : <AutoFixHighRounded />}
                aria-busy={recognizing} disabled={locked || !project.cues.length}
                onClick={() => void action("singers", async () => {
                  if (preflight && singerMode !== "references" && (!project.stems?.male || !project.stems?.female) && !await preflight([{ id: "separate", model_id: "gender" }], { label: "分析演唱角色", assetId: asset.id, revision: project.revision })) return;
                  await save();
                  onJob(await post<Job>(`/assets/${asset.id}/singers`, { mode: singerMode }));
                  setMessage(singerMode === "references" ? "参考身份匹配已加入任务，完成后重新加载查看候选和待复核时段。" : "演唱者识别已加入任务；完成后重新加载，可为识别出的角色设置名称和歌词颜色。");
                })}>{recognizing ? (busy === "singers" ? "正在提交识别…" : "演唱者识别中…") : singerMode === "references" ? "匹配参考身份" : singerMode === "voices" ? "分析多个演唱者 · 实验" : "识别男声 / 女声"}</Button>
              </details>
              <details><summary>字幕与画面</summary>
            <div className="editor-tool-section editor-subtitle-export">
              <TextField
                select
                size="small"
                label="字幕格式"
                value={downloadFormat}
                onChange={(event) =>
                  setDownloadFormat(event.target.value as typeof downloadFormat)
                }
                sx={{ minWidth: 90 }}
              >
                <MenuItem value="ass">ASS</MenuItem>
                <MenuItem value="srt">SRT</MenuItem>
                <MenuItem value="lrc">LRC</MenuItem>
              </TextField>
              <Button
                startIcon={<DownloadRounded />}
                disabled={
                  locked ||
                  !project.cues.length
                }
                onClick={() =>
                  void action("subtitle", async () => {
                    await save();
                    await downloadSubtitles(asset.id, downloadFormat);
                  })
                }
              >
                下载字幕
              </Button>
            </div>
                <div className="option-grid" id="lyric-style-panel" style={{ marginTop: 16 }}>
                  <TextField select size="small" label="歌词字体" value={style.font_family || ""} onChange={event => change({ ...project, subtitle_style: { ...style, font_family: event.target.value } })} helperText="系统字体用于本机预览与导出，字体按需读取">
                    <MenuItem value="">按语言自动选择</MenuItem>
                    {style.font_family && !fonts.includes(style.font_family) && <MenuItem value={style.font_family}>{style.font_family}（需安装）</MenuItem>}
                    {fonts.map(family => <MenuItem key={family} value={family}>{family}</MenuItem>)}
                  </TextField>
                  <TextField
                    select
                    size="small"
                    label="歌词高亮"
                    value={style.mode}
                    onChange={(event) =>
                      change({
                        ...project,
                        subtitle_style: {
                          ...style,
                          mode: event.target.value as typeof style.mode,
                        },
                      })
                    }
                  >
                    <MenuItem value="karaoke">逐字跟唱（需时间戳）</MenuItem>
                    <MenuItem value="static">整行显示</MenuItem>
                    <MenuItem value="sweep">整行匀速扫色</MenuItem>
                  </TextField>
                  <TextField select size="small" label="歌词布局" value={style.layout || "ktv"}
                    onChange={event => change({ ...project, subtitle_style: { ...style, layout: event.target.value as "center" | "ktv" } })}>
                    <MenuItem value="center">居中</MenuItem>
                    <MenuItem value="ktv">KTV 左右交替</MenuItem>
                  </TextField>
                  <FormControlLabel control={<Checkbox checked={!!style.show_chords} disabled={!project.harmony}
                    onChange={(_, checked) => change({ ...project, subtitle_style: { ...style, show_chords: checked } })} />}
                    label="歌词旁显示和弦" />
                  {!project.harmony && <Typography variant="caption" color="text.secondary">先在和声练习中分析并保存和弦，才可显示和弦字幕。</Typography>}
                  <TextField
                    size="small"
                    type="number"
                    label="字号"
                    value={style.font_size}
                    slotProps={{ htmlInput: { min: 24, max: 80 } }}
                    onChange={(event) =>
                      change({
                        ...project,
                        subtitle_style: {
                          ...style,
                          font_size: Number(event.target.value),
                        },
                      })
                    }
                  />
                  <TextField
                    size="small"
                    type="color"
                    label="高亮颜色"
                    value={style.color}
                    onChange={(event) =>
                      change({
                        ...project,
                        subtitle_style: { ...style, color: event.target.value },
                      })
                    }
                  />
                  <FormControlLabel
                    control={
                      <Checkbox
                        checked={style.next_line}
                        onChange={(_, checked) =>
                          change({
                            ...project,
                            subtitle_style: { ...style, next_line: checked },
                          })
                        }
                      />
                    }
                    label="显示下一行"
                  />
                </div>
              </details>
            </div>
          </div>
          {project.singer_identity && <div className="panel"><details>
              <summary>参考身份候选与待复核时段（{project.singer_identity.events.length}）</summary>
              <Typography variant="caption">相似度未校准为正确概率；这里展示前 50 行，完整事件可从和声页导出歌曲分析包。</Typography>
              {project.singer_identity.events.slice(0, 50).map(event => <Typography key={event.cue_index} variant="body2">
                {formatTime(event.start)}–{formatTime(event.end)} · {{ known_identity: "身份候选", unknown_identity: "未知身份", overlap_detected: "重叠待处理", insufficient_evidence: "证据不足" }[event.status]}
                {event.candidates.slice(0, 3).map(candidate => ` · ${project.singer_identity!.identities.find(identity => identity.singer_id === candidate.singer_id)?.display_name || candidate.singer_id} ${candidate.score.toFixed(3)}`).join("")}
              </Typography>)}
            </details></div>}
          {(!!Object.keys(project.singers || {}).length || project.cues.some(item => item.role === "duet")) && <div className="panel">
            <details>
              <summary>演唱者名称与歌词颜色（{Object.keys(project.singers || {}).length}）</summary>
              <Typography variant="caption" color="text.secondary">每位演唱者设置一次，即应用到其所有歌词、时间轴及字幕导出；请试听核对识别结果。</Typography>
              <div className="singer-config-list">
                {Object.entries(project.singers || {}).sort(([a], [b]) => a.localeCompare(b)).map(([id, singer]) => {
                  const sample = project.cues.find(item => item.singer_id === id);
                  const color = singer.color || (sample ? singerTimelineColor(sample, project) : id.startsWith("male") ? roleColors.male : roleColors.female);
                  return <div className="singer-config-row" key={id}>
                    <TextField size="small" label={id.replace("male", "男声").replace("female", "女声")}
                      value={singer.display_name} slotProps={{ htmlInput: { maxLength: 40 } }}
                      onChange={event => change({ ...project, singers: { ...project.singers, [id]: { ...singer, display_name: event.target.value } } })} />
                    <TextField size="small" type="color" label="歌词颜色" value={color}
                      onChange={event => change({ ...project, singers: { ...project.singers, [id]: { ...singer, color: event.target.value } } })} />
                  </div>;
                })}
                {project.cues.some(item => item.role === "duet") && <div className="singer-config-row">
                  <Typography variant="body2">男女合唱</Typography>
                  <TextField size="small" type="color" label="合唱歌词颜色" value={project.role_colors?.duet || roleColors.duet}
                    onChange={event => change({ ...project, role_colors: { ...project.role_colors, duet: event.target.value } })} />
                </div>}
              </div>
            </details>
          </div>}
          {cue && (
            <div className="panel cue-editor">
              <div className="section-heading">
                <Typography variant="subtitle1">
                  编辑第 {selected + 1} 行
                </Typography>
                <Chip
                  size="small"
                  variant="outlined"
                  color={cue.words?.length ? "secondary" : "default"}
                  label={
                    cue.words?.length
                      ? `${cue.words.length} 个${cue.word_timing_source === "manual" ? "手工" : "对齐"}片段`
                      : "行级时间"
                  }
                />
              </div>
              <TextField
                fullWidth
                label="歌词与注音"
                helperText="任意语言可写 {文字|读音}，如 {你好|nǐ hǎo}、{世界|せかい}。Ctrl+Enter 应用修改；Alt+↑/↓ 切行。"
                value={draft.text}
                onChange={(event) =>
                  setDraft({ ...draft, text: event.target.value })
                }
              />
              <div className="option-grid" style={{ marginTop: 16 }}>
                <TextField select size="small" label="演唱角色" value={draft.role} onChange={event => setDraft({ ...draft, role: event.target.value as LyricRole, singer_id: undefined })}>
                  {Object.entries(roleLabels).map(([role, label]) => <MenuItem key={role} value={role}>{label}</MenuItem>)}
                </TextField>
                {(draft.role === "male" || draft.role === "female") && <TextField select size="small" label="演唱者" value={draft.singer_id || ""} onChange={event => setDraft({ ...draft, singer_id: event.target.value || undefined })}
                  helperText={cue.role_source === "auto" && !cue.singer_id ? "音色尚未可靠区分，可手动指定" : undefined}>
                  <MenuItem value="">仅显示{roleLabels[draft.role]}</MenuItem>
                  {Object.entries(project.singers || {}).filter(([id]) => id.startsWith(draft.role + "-")).map(([id, singer]) => <MenuItem key={id} value={id}>{singer.display_name}</MenuItem>)}
                  {Array.from({ length: 9 }, (_, i) => `${draft.role}-${i + 1}`).filter(id => !project.singers?.[id]).slice(0, 1).map(id => <MenuItem key={id} value={id}>新增{roleLabels[draft.role]} {id.split("-")[1]}</MenuItem>)}
                </TextField>}
                <TextField
                  type="number"
                  size="small"
                  label="开始（秒）"
                  value={draft.start}
                  slotProps={{ htmlInput: { min: 0, step: 0.01 } }}
                  onChange={(event) =>
                    setDraft({ ...draft, start: Number(event.target.value) })
                  }
                />
                <TextField
                  type="number"
                  size="small"
                  label="结束（秒）"
                  value={draft.end}
                  slotProps={{ htmlInput: { min: 0, step: 0.01 } }}
                  onChange={(event) =>
                    setDraft({ ...draft, end: Number(event.target.value) })
                  }
                />
              </div>
              <Stack
                direction="row"
                spacing={1}
                sx={{ justifyContent: "space-between", mt: 1.5 }}
              >
                <Button
                  size="small"
                  onClick={() =>
                    setDraft({ ...draft, start: Math.round(time * 100) / 100 })
                  }
                >
                  开始 = 当前播放位置
                </Button>
                <Button size="small" onClick={() => setDraft({ ...draft, end: Math.round(time * 100) / 100 })}>结束 = 当前播放位置</Button>
                <Button
                  variant="contained"
                  size="small"
                  disabled={!pending}
                  onClick={apply}
                >
                  应用修改
                </Button>
              </Stack>
              <WordTimingEditor key={`${asset.id}-${selected}`} text={draft.text} start={draft.start} end={draft.end}
                words={draft.words} blocks={draft.timing_blocks} time={time}
                onChange={(timing_blocks, words) => setDraft({ ...draft, timing_blocks, words })}
                onSeek={time => setSeek({ time, key: Date.now() })} />
              <details style={{ marginTop: 16 }}>
                <summary>逐词时间修正（{draft.words?.length || 0} 段）</summary>
                <Typography variant="caption" color="text.secondary">可修正对齐片段的文字和起止时间；各段文字拼接须与本行一致，时间不得重叠。</Typography>
                <div className="lyric-word-editor">
                  {(draft.words || []).map((word, index) => ["text", "start", "end"].map(field => <TextField key={`${index}-${field}`} size="small" label={`${index + 1} ${field === "text" ? "文字" : field === "start" ? "开始" : "结束"}`} type={field === "text" ? "text" : "number"} value={word[field as keyof Word]} slotProps={{ htmlInput: { step: .01 } }} onChange={event => setDraft({ ...draft, timing_blocks: undefined, words: draft.words?.map((item, i) => i === index ? { ...item, [field]: field === "text" ? event.target.value : Number(event.target.value) } : item) })} />))}
                </div>
                <Button size="small" onClick={() => setDraft({ ...draft, timing_blocks: undefined, words: [...(draft.words || []), { text: "", start: draft.words?.at(-1)?.end ?? draft.start, end: draft.end }] })}>添加时间片段</Button>
                <Button size="small" disabled={!draft.words?.length} onClick={() => setDraft({ ...draft, timing_blocks: undefined, words: draft.words?.slice(0, -1) })}>移除末段</Button>
                <Button size="small" disabled={!draft.words?.length} onClick={() => setDraft({ ...draft, timing_blocks: undefined, words: undefined })}>清除逐词时间</Button>
              </details>
            </div>
          )}
        </div>
        <div className="panel lyrics-panel">
          <Stack spacing={1} sx={{ mb: 2 }}>
            <TextField select size="small" label="显示歌词" value={filter} onChange={event => setFilter(event.target.value)}>
              <MenuItem value="review">待复核</MenuItem><MenuItem value="all">全部角色</MenuItem><MenuItem value="uncertain">待试听 / 待辨认</MenuItem>
              {Object.entries(roleLabels).map(([role, label]) => <MenuItem key={role} value={role}>{label}</MenuItem>)}
            </TextField>
            <Stack direction="row" spacing={1}>
              <TextField select size="small" label="平移范围" value={shiftScope} onChange={event => setShiftScope(event.target.value)} sx={{ minWidth: 95 }}><MenuItem value="selected">当前行</MenuItem><MenuItem value="after">当前及以后</MenuItem><MenuItem value="all">全曲</MenuItem></TextField>
              <TextField size="small" type="number" label="偏移秒数" value={offset} slotProps={{ htmlInput: { step: .1 } }} onChange={event => setOffset(Number(event.target.value))} />
              <Button onClick={shift}>平移</Button>
            </Stack>
            <Typography variant="caption">正数延后，负数提前；保留逐词间隔。播放器校准偏移仅影响试听。</Typography>
          </Stack>
          <Stack direction="row" sx={{ gap: 1, flexWrap: "wrap", mb: 2 }}>
            <Typography role="status">{project.cues.some(item => !item.reviewed) ? `${project.cues.filter(item => !item.reviewed).length} 行待复核` : "歌词复核完成"}</Typography>
            <Button disabled={!project.cues.some(item => !item.reviewed)} onClick={() => { const next = nextReviewIndex(project.cues, selected); if (next >= 0) select(next); }}>下一待复核</Button>
            <Button disabled={!cue || !!cue.reviewed && !pending} onClick={confirmReview}>确认并到下一待复核</Button>
          </Stack>
          <div className="section-heading">
            <Typography variant="subtitle1">歌词时间轴</Typography>
            <Tooltip title="在当前播放位置添加一行">
              <IconButton
                aria-label="添加歌词行"
                onClick={() => {
                  try {
                    const { value } = applied();
                    const start = Math.round(time * 100) / 100;
                    if (
                      value.cues.some(
                        (item) => rolesConflict(draft.role, item.role) && item.start <= start && start < item.end,
                      )
                    )
                      throw new Error(
                        "当前位置已有歌词，请移动到空白时间段再添加。",
                      );
                    const next = value.cues.find((item) => rolesConflict(draft.role, item.role) && item.start > start);
                    const end = Math.min(
                      next?.start ?? value.duration,
                      start + 3,
                    );
                    if (end <= start) throw new Error("视频末尾无法添加歌词。");
                    const added: Cue = {
                      start,
                      end,
                      tokens: [{ text: "新歌词", ruby: "" }],
                      reviewed: false,
                      role: draft.role,
                    };
                    const cues = [...value.cues, added].sort(
                      (a, b) => a.start - b.start,
                    );
                    const updated = { ...value, cues };
                    change(updated);
                    pick(updated, cues.indexOf(added));
                  } catch (cause) {
                    setError((cause as Error).message);
                  }
                }}
              >
                <AddRounded />
              </IconButton>
            </Tooltip>
          </div>
          {!project.cues.length && (
            <div className="empty-state small">
              <Typography variant="h6">把歌词带进来</Typography>
              <Typography color="text.secondary">
                导入歌词母本，或从当前播放位置添加第一行。
              </Typography>
              <Button onClick={() => setImportOpen(true)}>导入歌词</Button>
            </div>
          )}
          <div className="cue-list">
            {project.cues.map((item, index) => (filter === "all" || (filter === "review" ? !item.reviewed : filter === "uncertain" ? ["时间待打点", "对齐待试听", "逐字待校"].includes(timingWarning(item)) || item.role_source === "auto" && (item.role === "lead" || project.singer_mode === "voices" && !item.singer_id) : (item.role || "lead") === filter)) && (
              <div
                key={index}
                className={`cue-row ${index === selected ? "selected" : ""} ${current.includes(item) ? "current" : ""} ${alignmentHighlight(item) ? `alignment-${alignmentHighlight(item)}` : ""}`}
                style={{ "--cue-color": singerTimelineColor(item, project) } as CSSProperties}
              >
                <button className="cue-content" onClick={() => select(index)}>
                  <span className="cue-time">
                    {String(index + 1).padStart(2, "0")} ·{" "}
                    {formatTime(item.start)} — {formatTime(item.end)}
                  </span>
                  <span>{item.role && item.role !== "lead" ? `${singerLabel(item, project)} · ` : ""}{cueText(item)}</span>
                  {item.role_source === "auto" && (item.role === "lead" || project.singer_mode === "voices" && !item.singer_id) && <span className="cue-word-mark">演唱者待辨认</span>}
                  {timingWarning(item) && <span className="cue-word-mark">{alignmentHighlight(item) === "unmatched" ? "未匹配音频 · " : ""}{timingWarning(item)}</span>}
                  {item.words?.length ? (
                    <span className="cue-word-mark">{item.word_timing_source === "manual" ? "手工逐词时间" : "逐字时间已就绪"}</span>
                  ) : null}
                </button>
                <IconButton
                  size="small"
                  aria-label={`删除第 ${index + 1} 行`}
                  onClick={() => {
                    let snapshot;
                    try { snapshot = applied(); } catch (cause) { setError((cause as Error).message); return; }
                    const target = project.cues[index];
                    const targetIndex = target === cue ? snapshot.index : snapshot.value.cues.indexOf(target);
                    if (targetIndex < 0) return;
                    const value = { ...snapshot.value, cues: snapshot.value.cues.filter((_, i) => i !== targetIndex) };
                    change(value);
                    pick(
                      value,
                      Math.max(0, Math.min(selected, value.cues.length - 1)),
                    );
                  }}
                >
                  <DeleteOutlineRounded fontSize="small" />
                </IconButton>
              </div>
            ))}
          </div>
        </div>
        <div className="lyric-overview panel">
          <div className="lyric-timeline-heading">
            <div>
              <Typography variant="subtitle2">歌词总览</Typography>
              <Typography variant="caption" color="text.secondary">点击色块选中歌词 · 放大查看句子</Typography>
            </div>
            <div className="lyric-timeline-toolbar">
            <Typography variant="caption" color="text.secondary">横向缩放</Typography>
            <IconButton size="small" aria-label="缩小歌词时间轴" disabled={timelineZoom === 1} onClick={() => setTimelineZoom(timelineZoom / 2)}><ZoomOutRounded fontSize="small" /></IconButton>
            <input aria-label="歌词时间轴横向缩放" type="range" min="0" max="4" step="1" value={Math.log2(timelineZoom)} onChange={event => setTimelineZoom(2 ** Number(event.target.value))} />
            <IconButton size="small" aria-label="放大歌词时间轴" disabled={timelineZoom === 16} onClick={() => setTimelineZoom(timelineZoom * 2)}><ZoomInRounded fontSize="small" /></IconButton>
            <Typography variant="caption" sx={{ minWidth: 28 }}>{timelineZoom}×</Typography>
            <Tooltip title="将当前播放位置移到时间轴中央"><IconButton size="small" aria-label="定位当前播放头" onClick={focusTimeline}><MyLocationRounded fontSize="small" /></IconButton></Tooltip>
            </div>
          </div>
          <div className={`lyric-timeline-layout${timelineRows.some(row => row.childCount) ? " has-singers" : ""}`}>
            <div className="lyric-timeline-labels">
              <span className="lyric-timeline-label-heading">角色</span>
              {timelineRows.map(row => {
                const sample = project.cues[row.cueIndices[0]];
                const swatch = row.child ? singerTimelineColor(sample, project)
                  : project.role_colors?.[row.role] || roleColors[row.role] || "#B8CCD4";
                const label = <><i style={{ background: swatch }} /><span className="lyric-timeline-label-name">{row.label}</span></>;
                return row.childCount ? <button key={row.id} type="button" className="lyric-timeline-label lyric-timeline-label-toggle"
                  aria-label={`${row.label}演唱者总览`} aria-expanded={expandedTimelineRoles.includes(row.role)}
                  onClick={() => setExpandedTimelineRoles(previous => previous.includes(row.role) ? previous.filter(role => role !== row.role) : [...previous, row.role])}>
                  {label}<span className="lyric-timeline-label-count">{row.childCount}</span><span className="lyric-timeline-chevron" aria-hidden="true">{expandedTimelineRoles.includes(row.role) ? "▾" : "▸"}</span>
                </button> : <div key={row.id} className={`lyric-timeline-label${row.child ? " child" : ""}`} title={row.label}>{label}</div>;
              })}
            </div>
          <div className="lyric-timeline-scroll" ref={timelineScroll} aria-label="可横向滚动的歌词角色时间总览"
            onWheel={() => { timelineFollowPausedUntil.current = Date.now() + 3000; }}
            onPointerDown={() => { timelineFollowPausedUntil.current = Date.now() + 3000; }}>
            <div className="lyric-timeline" style={{ width: `${timelineZoom * 100}%`, height: 34 + Math.max(1, timelineRows.length) * 42 }}>
              {timelineRows.map((row, index) => <div key={row.id} className="lyric-timeline-lane" style={{ top: 34 + index * 42 }} />)}
              {Array.from({ length: Math.floor(timelineDuration / tickStep) + 1 }, (_, index) => index * tickStep).map(tick =>
                <div key={tick} className="lyric-timeline-tick" style={{ left: `${tick / timelineDuration * 100}%` }}><span>{formatTime(tick)}</span></div>)}
              {timelineRows.flatMap((row, lane) => row.cueIndices.map(index => {
                const item = project.cues[index];
                return <Tooltip key={`${row.id}-${index}`} arrow title={`${alignmentHighlight(item) === "unmatched" ? "未匹配音频 · " : alignmentHighlight(item) === "uncertain" ? "对齐待试听 · " : ""}${singerLabel(item, project)} · ${formatTime(item.start)} — ${formatTime(item.end)} · ${cueText(item)}`}>
                <button className={`lyric-timeline-segment${current.includes(item) ? " playing" : ""}${alignmentHighlight(item) ? ` alignment-${alignmentHighlight(item)}` : ""}`}
                  aria-label={`${alignmentHighlight(item) === "unmatched" ? "未匹配音频 · " : ""}${row.label} · 第 ${index + 1} 行 ${singerLabel(item, project)} ${cueText(item)}`}
                  aria-pressed={index === selected} onClick={() => select(index)}
                  style={{ left: `${item.start / timelineDuration * 100}%`, width: `${(item.end - item.start) / timelineDuration * 100}%`, top: 40 + lane * 42, "--cue-color": singerTimelineColor(item, project) } as CSSProperties}>
                  <span className="lyric-timeline-segment-text">{cueText(item)}</span>
                </button>
              </Tooltip>;}))}
              <div className="lyric-timeline-cursor" style={{ left: `${time / timelineDuration * 100}%` }} />
            </div>
          </div>
          </div>
          {cue ? <div className="lyric-timeline-selection" style={{ "--cue-color": singerTimelineColor(cue, project) } as CSSProperties}>
            <span className="lyric-timeline-selection-meta">第 {selected + 1} 行 · {singerLabel(cue, project)}<span>{formatTime(cue.start)} — {formatTime(cue.end)}</span></span>
            <span className="lyric-timeline-selection-text">{cueText(cue)}</span>
          </div> : <Typography variant="body2" color="text.secondary" sx={{ pt: 1.5 }}>导入歌词后，在这里查看全曲角色与句子分布。</Typography>}
        </div>
      </fieldset>
      <Dialog open={reflowText !== null} onClose={() => setReflowText(null)} maxWidth="md" fullWidth>
        <DialogTitle>重新分句</DialogTitle>
        <DialogContent>
          <Stack spacing={2} sx={{ pt: 1 }}>
            <Typography variant="body2" color="text.secondary">调整每句字数后点击“一键换行”，也可直接增删换行。保留角色、演唱者、注音和已有逐字时间；不同演唱者须分行。没有逐字时间的句子按原句时长分配，应用后请试听校准。</Typography>
            <TextField multiline minRows={5} maxRows={12} label="现有歌词分句" value={reflowText || ""}
              onChange={event => setReflowText(event.target.value)} />
            <Stack direction="row" sx={{ alignItems: "center", gap: 1, flexWrap: "wrap" }}>
              <TextField size="small" type="number" label="每句最多字数" value={lineLimit} sx={{ width: 140 }}
                slotProps={{ htmlInput: { min: 6, max: 80 } }} onChange={event => setLineLimit(Number(event.target.value))} />
              <Button variant="outlined" disabled={locked || !reflowText?.trim()} onClick={() => {
                try { setReflowText(wrapLyrics(reflowText || "", lineLimit)); setError(""); }
                catch (cause) { setError((cause as Error).message); }
              }}>一键换行</Button>
              <Typography variant="caption" color="text.secondary">{project.cues.length} 行 → {reflowPreview?.value?.cues.length ?? "—"} 行</Typography>
            </Stack>
            {(reflowPreview?.error || error) && <Alert severity="error">{reflowPreview?.error || error}</Alert>}
            {reflowPreview?.value &&
              <div className="lyric-wrap-preview" aria-label="重新分句预览">
                {reflowPreview.value.cues.map((cue, index) => <div key={index} className={visibleLyricLength(cueText(cue)) > lineLimit ? "too-long" : ""}>
                  <span>{index + 1} · {visibleLyricLength(cueText(cue))} 字</span>{cueText(cue)}
                  <Typography variant="caption" component="p" color="text.secondary">{formatTime(cue.start)} — {formatTime(cue.end)} · {singerLabel(cue, project)}{!cue.words?.length ? " · 行级时间，需试听" : ""}</Typography>
                </div>)}
              </div>}
          </Stack>
        </DialogContent>
        <DialogActions>
          <Button onClick={() => setReflowText(null)}>取消</Button>
          <Button variant="contained" disabled={locked || !reflowPreview?.value} onClick={() => {
            const value = reflowPreview?.value;
            if (!value) return;
            const index = Math.max(0, value.cues.findIndex(item => item.start <= (cue?.start ?? 0) && item.end > (cue?.start ?? 0)
              && item.role === cue?.role && item.singer_id === cue?.singer_id));
            change(value); pick(value, index); setReflowText(null);
            setMessage(`已重新分句为 ${value.cues.length} 行，可试听、撤销并保存。`);
          }}>应用分句</Button>
        </DialogActions>
      </Dialog>
      <Dialog open={confirmImportOpen} onClose={() => setConfirmImportOpen(false)} maxWidth="sm" fullWidth>
        <DialogTitle>应用歌词母本</DialogTitle>
        <DialogContent>
          <Typography>当前歌词会替换为这份母本，工程中的时间轴仍可随时修改。</Typography>
          <Typography variant="body2" color="text.secondary">{trustMaster ? "这份母本将标记为可信。" : "导入后仍可继续核对来源和逐行时间。"}</Typography>
        </DialogContent>
        <DialogActions>
          <Button onClick={() => setConfirmImportOpen(false)}>取消</Button>
          <Button variant="contained" onClick={() => void importLyrics()}>应用歌词</Button>
        </DialogActions>
      </Dialog>
    </section>
  );
}

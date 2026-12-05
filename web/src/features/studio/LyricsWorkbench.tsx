import { useEffect, useMemo, useRef, useState, type CSSProperties } from "react";
import {
  Alert,
  Button,
  Checkbox,
  Chip,
  CircularProgress,
  Dialog,
  DialogActions,
  DialogContent,
  DialogTitle,
  FormControlLabel,
  IconButton,
  MenuItem,
  Popover,
  Stack,
  Tab,
  Tabs,
  TextField,
  Tooltip,
  Typography,
} from "@mui/material";
import {
  AddRounded,
  AutoFixHighRounded,
  CheckRounded,
  DeleteOutlineRounded,
  DownloadRounded,
  FileUploadOutlined,
  KeyboardRounded,
  MyLocationRounded,
  PaletteOutlined,
  PeopleOutlineRounded,
  RedoRounded,
  SaveOutlined,
  SearchRounded,
  SubtitlesOutlined,
  TranslateRounded,
  TuneRounded,
  UndoRounded,
  ZoomInRounded,
  ZoomOutRounded,
} from "@mui/icons-material";
import { api, downloadSubtitles, post, put } from "../../api";
import type { Preflight } from "../../capabilities";
import { activeEditorJob } from "../../jobs";
import {
  activeCues,
  alignmentHighlight,
  cueText,
  editCue,
  formatTime,
  lyricCharacters,
  notation,
  parseLrc,
  reflowCues,
  replaceCue,
  roleColors,
  roleLabels,
  rolesConflict,
  shiftCues,
  singerLabel,
  singerTimelineColor,
  timingWarning,
} from "../../lyrics";
import "../../lyrics.css";
import {
  lyricCandidates,
  normalizeLyricSongTitle,
  referenceLyrics,
  visibleLyricLength,
  wrapLyrics,
  type LyricCandidate,
  type LyricSearchResult,
} from "../../lyricSearch";
import Player from "../../Player";
import { lyricTimelineRows, timelineFollowScrollLeft, timelineScrollLeft, timelineTickStep } from "../../timelineView";
import type { Asset, Cue, Job, LyricRole, Project, Settings, StudioCapabilities, Token, Word } from "../../types";
import WordTimingEditor from "../../WordTimingEditor";
import {
  nextReviewIndex,
  projectEdits,
  rememberSong,
  rememberView,
  songView,
  type EditActions,
  type WorkspaceTask,
} from "../../workspace";

// #region Types
interface Props {
  asset: Asset;
  project: Project;
  settings: Settings;
  capabilities: StudioCapabilities;
  jobs: Job[];
  initialTask?: WorkspaceTask;
  onProjectChange: (project: Project) => void;
  onSaveStatus: (status: "saved" | "saving" | "dirty" | "error") => void;
  onDirty: (dirty: boolean) => void;
  onActions?: (actions: EditActions) => void;
  onJob: (job: Job) => void;
  onOpenSettings: () => void;
  preflight: Preflight;
}
// #endregion

// #region Component
export default function LyricsWorkbench({
  asset,
  project,
  settings,
  capabilities,
  jobs,
  initialTask,
  onProjectChange,
  onSaveStatus,
  onDirty,
  onActions,
  onJob,
  onOpenSettings,
  preflight,
}: Props) {
  const initialContext = useRef(songView(asset.id, "lyrics"));
  const [selected, setSelected] = useState(() => {
    if (initialTask === "lyrics-review") {
      const idx = project.cues.findIndex((c) => !c.reviewed);
      if (idx >= 0) return idx;
    }
    if (initialTask === "align") {
      const idx = project.cues.findIndex((c) => ["时间待打点", "对齐待试听", "逐字待校"].includes(timingWarning(c)));
      if (idx >= 0) return idx;
    }
    const targetTime = initialContext.current.selectedTime ?? initialContext.current.time;
    return Math.max(0, project.cues.findIndex((c) => c.start <= targetTime && targetTime < c.end));
  });
  const [time, setTime] = useState(initialContext.current.time);
  const [seek, setSeek] = useState<{ time: number; key: number }>();
  const [textInput, setTextInput] = useState(() => (project.cues[0] ? notation(project.cues[0]) : ""));
  const [textError, setTextError] = useState("");
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");

  // Filtering, shifting & timeline zoom
  const [filter, setFilter] = useState(
    initialTask === "lyrics-review" ? "review" : initialTask === "align" ? "uncertain" : "all",
  );
  const [shiftScope, setShiftScope] = useState<"selected" | "after" | "all">("after");
  const [offset, setOffset] = useState(0.2);
  const [timelineZoom, setTimelineZoom] = useState(initialContext.current.zoom || 1);
  const [expandedTimelineRoles, setExpandedTimelineRoles] = useState<string[]>([]);

  // Interactive Tap-Timing Mode
  const [tapMode, setTapMode] = useState(false);
  const [tapIndex, setTapIndex] = useState(0);

  // Visual Ruby Popover
  const [rubyAnchor, setRubyAnchor] = useState<{ el: HTMLElement; tokenIndex: number; text: string; ruby: string } | null>(
    null,
  );

  // Dialogs: Import/Search, AI Align, Singers, Style & Subtitle Export, Reflow
  const [importOpen, setImportOpen] = useState(initialTask === "import" || Boolean(project.lyrics_search));
  const [importTab, setImportTab] = useState<"paste" | "online">(project.lyrics_search ? "online" : "paste");
  const [importText, setImportText] = useState("");
  const [lineLimit, setLineLimit] = useState(14);
  const [trustMaster, setTrustMaster] = useState(false);
  const [songQuery, setSongQuery] = useState(() => project.reference?.song || normalizeLyricSongTitle(asset.title));
  const [artistQuery, setArtistQuery] = useState(() => project.reference?.artist || "");
  const [versionQuery, setVersionQuery] = useState("");
  const [candidates, setCandidates] = useState<LyricCandidate[]>([]);
  const [chosenCandidate, setChosenCandidate] = useState<number | null>(null);
  const [searchResult, setSearchResult] = useState<LyricSearchResult | null>(null);

  const [alignDialogOpen, setAlignDialogOpen] = useState(false);
  const [alignScope, setAlignScope] = useState<"all" | "uncertain" | "current" | "role">("all");
  const [alignTrusted, setAlignTrusted] = useState(project.reference?.reviewed === true);

  const [singerDialogOpen, setSingerDialogOpen] = useState(false);
  const [singerMode, setSingerMode] = useState<"gender" | "voices" | "references">(
    settings.singer_mode === "voices" ? "voices" : "gender",
  );

  const [styleDialogOpen, setStyleDialogOpen] = useState(false);
  const [fonts, setFonts] = useState<string[]>([]);
  const [reflowText, setReflowText] = useState<string | null>(null);

  const lyricFileRef = useRef<HTMLInputElement>(null);
  const timelineScroll = useRef<HTMLDivElement>(null);
  const timelineFollowPausedUntil = useRef(0);
  const undoStack = useRef<Project[]>([]);
  const redoStack = useRef<Project[]>([]);
  const dirtyRef = useRef(false);
  const savingRef = useRef(false);
  const latestProjectRef = useRef(project);
  const timeRef = useRef(time);

  latestProjectRef.current = project;
  timeRef.current = time;

  const activeJob = activeEditorJob(jobs, asset.id);
  const cue = project.cues[selected];

  // Sync textInput whenever selected cue or external project revision changes.
  useEffect(() => {
    const current = project.cues[selected];
    setTextInput(current ? notation(current) : "");
    setTextError("");
  }, [selected, project.revision, project.cues.length]);

  useEffect(() => {
    if (!styleDialogOpen || fonts.length > 0) return;
    void api<{ families: string[] }>("/fonts")
      .then((res) => setFonts(res.families))
      .catch(() => setFonts([]));
  }, [styleDialogOpen, fonts.length]);

  // Remember playback and timeline view positions.
  useEffect(() => {
    rememberSong(asset.id, { time });
    rememberView(asset.id, "lyrics", { selectedTime: cue?.start, zoom: timelineZoom });
  }, [asset.id, time, selected, timelineZoom, cue?.start]);

  useEffect(() => () => rememberSong(asset.id, { time: timeRef.current }, true), [asset.id]);

  // Timeline auto-scroll follow
  const focusTimelineAt = (pos: number) => {
    const view = timelineScroll.current;
    if (!view) return;
    timelineFollowPausedUntil.current = 0;
    view.scrollLeft = timelineScrollLeft(Math.max(1, project.duration), pos, view.clientWidth, view.scrollWidth);
  };

  useEffect(() => {
    const frame = requestAnimationFrame(() => focusTimelineAt(timeRef.current));
    return () => cancelAnimationFrame(frame);
  }, [timelineZoom, project.duration, asset.id]);

  useEffect(() => {
    const view = timelineScroll.current;
    if (!view || Date.now() < timelineFollowPausedUntil.current) return;
    view.scrollLeft = timelineFollowScrollLeft(
      Math.max(1, project.duration),
      time,
      view.clientWidth,
      view.scrollWidth,
      view.scrollLeft,
    );
  }, [time, timelineZoom, project.duration]);

  // #region Mutation & Auto-save
  const markDirty = (value: boolean) => {
    dirtyRef.current = value;
    onDirty(value);
    onSaveStatus(value ? "dirty" : "saved");
  };

  const commitProject = (next: Project, nextSelected?: number, recordUndo = true) => {
    if (recordUndo) {
      undoStack.current = [...undoStack.current.slice(-49), latestProjectRef.current];
      redoStack.current = [];
    }
    latestProjectRef.current = next;
    onProjectChange(next);
    if (nextSelected !== undefined) {
      const clamped = Math.max(0, Math.min(nextSelected, Math.max(0, next.cues.length - 1)));
      setSelected(clamped);
      const targetCue = next.cues[clamped];
      setTextInput(targetCue ? notation(targetCue) : "");
    }
    markDirty(true);
    setError("");
  };

  const persistEdits = async (): Promise<Project> => {
    const snapshot = latestProjectRef.current;
    if (!dirtyRef.current) return snapshot;
    if (activeJob) throw new Error("请等待后台任务完成后再保存");
    if (savingRef.current) return snapshot;
    savingRef.current = true;
    onSaveStatus("saving");
    try {
      const saved = await put<Project>(`/assets/${asset.id}/edits`, projectEdits(snapshot));
      if (latestProjectRef.current === snapshot) {
        latestProjectRef.current = saved;
        onProjectChange(saved);
        dirtyRef.current = false;
        onDirty(false);
        onSaveStatus("saved");
      } else {
        latestProjectRef.current = { ...latestProjectRef.current, revision: saved.revision };
        onSaveStatus("dirty");
      }
      return saved;
    } catch (cause) {
      onSaveStatus("error");
      throw cause;
    } finally {
      savingRef.current = false;
      if (dirtyRef.current && !activeJob && !tapMode) {
        setTimeout(() => void persistEdits().catch((c) => setError((c as Error).message)), 400);
      }
    }
  };

  // Debounced auto-save (pauses during interactive tap-timing so spacebar taps stay lag-free).
  useEffect(() => {
    if (!dirtyRef.current || activeJob || tapMode) return;
    const timer = setTimeout(() => {
      void persistEdits().catch((cause) => setError((cause as Error).message));
    }, 900);
    return () => clearTimeout(timer);
  }, [project, activeJob, tapMode]);

  useEffect(() => {
    onActions?.({
      save: persistEdits,
      discard: () => {
        undoStack.current = [];
        redoStack.current = [];
        markDirty(false);
      },
    });
  });

  const handleUndoRedo = (isRedo: boolean) => {
    const source = isRedo ? redoStack : undoStack;
    const target = isRedo ? undoStack : redoStack;
    const snapshot = source.current.pop();
    if (!snapshot) return;
    target.current.push(latestProjectRef.current);
    const restored: Project = { ...snapshot, revision: latestProjectRef.current.revision };
    commitProject(restored, Math.min(selected, Math.max(0, restored.cues.length - 1)), false);
  };
  // #endregion

  // #region Inline Cue Editing
  const updateSelectedCue = (updater: (current: Cue) => Cue) => {
    if (!cue || activeJob) return;
    try {
      const updatedCue = updater(cue);
      const { value, index } = replaceCue(project, selected, updatedCue);
      commitProject(value, index);
    } catch (cause) {
      setError((cause as Error).message);
    }
  };

  const handleTextChange = (raw: string) => {
    setTextInput(raw);
    if (!cue || activeJob) return;
    try {
      const updated = editCue(cue, raw, cue.start, cue.end);
      const { value, index } = replaceCue(project, selected, updated);
      commitProject(value, index);
      setTextError("");
    } catch (cause) {
      setTextError((cause as Error).message);
    }
  };

  const updateTokens = (nextTokens: Token[]) => {
    if (!cue || activeJob) return;
    try {
      const plainChanged = nextTokens.map((t) => t.text).join("") !== cueText(cue);
      const updatedCue: Cue = {
        ...cue,
        tokens: nextTokens,
        ...(plainChanged ? { words: undefined, timing_blocks: undefined, alignment: undefined } : {}),
      };
      const { value, index } = replaceCue(project, selected, updatedCue);
      setTextInput(notation(updatedCue));
      commitProject(value, index);
      setTextError("");
    } catch (cause) {
      setError((cause as Error).message);
    }
  };

  const selectCue = (index: number, shouldSeek = true) => {
    const clamped = Math.max(0, Math.min(index, project.cues.length - 1));
    setSelected(clamped);
    const target = project.cues[clamped];
    if (target) {
      setTextInput(notation(target));
      setTextError("");
      if (shouldSeek) {
        setSeek({ time: target.start, key: Date.now() });
        requestAnimationFrame(() => focusTimelineAt(target.start));
      }
    }
  };
  // #endregion

  // #region Spacebar Tap-Timing Mode
  const startTapMode = () => {
    if (!project.cues.length || activeJob) return;
    const startIdx = Math.max(0, Math.min(selected, project.cues.length - 1));
    setTapIndex(startIdx);
    setTapMode(true);
    const rewindTo = startIdx > 0 ? Math.max(0, project.cues[startIdx - 1].start) : 0;
    setSeek({ time: rewindTo, key: Date.now() });
  };

  const tapMarkStart = () => {
    const curr = latestProjectRef.current;
    if (tapIndex >= curr.cues.length) {
      setTapMode(false);
      return;
    }
    const stamp = Math.round(timeRef.current * 100) / 100;
    const cues = curr.cues.map((c) => ({ ...c }));
    if (tapIndex > 0 && cues[tapIndex - 1].end > stamp) {
      cues[tapIndex - 1].end = Math.max(cues[tapIndex - 1].start + 0.05, stamp);
    } else if (tapIndex > 0 && stamp - cues[tapIndex - 1].end < 1.2) {
      cues[tapIndex - 1].end = Math.max(cues[tapIndex - 1].start + 0.05, stamp);
    }
    const minEnd = Math.min(curr.duration, Math.max(stamp + 2.5, cues[tapIndex].end));
    const nextStart = cues[tapIndex + 1]?.start;
    cues[tapIndex] = {
      ...cues[tapIndex],
      start: stamp,
      end: nextStart && nextStart > stamp + 0.1 ? Math.min(minEnd, nextStart) : minEnd,
      words: undefined,
      timing_blocks: undefined,
      reviewed: true,
    };
    const updated = { ...curr, cues };
    commitProject(updated, tapIndex);
    if (tapIndex + 1 < cues.length) {
      setTapIndex(tapIndex + 1);
      setSelected(tapIndex + 1);
    } else {
      setTapMode(false);
      setMessage("全曲按键打轴已完成，已自动保存！");
    }
  };

  const tapEndGap = () => {
    const curr = latestProjectRef.current;
    const prevIdx = Math.max(0, tapIndex - 1);
    if (!curr.cues[prevIdx]) return;
    const stamp = Math.round(timeRef.current * 100) / 100;
    if (stamp <= curr.cues[prevIdx].start + 0.05) return;
    const cues = curr.cues.map((c, i) => (i === prevIdx ? { ...c, end: stamp } : c));
    commitProject({ ...curr, cues }, tapIndex);
  };

  const tapStepBack = () => {
    const prev = Math.max(0, tapIndex - 1);
    setTapIndex(prev);
    setSelected(prev);
    setSeek({ time: Math.max(0, timeRef.current - 2.5), key: Date.now() });
  };

  useEffect(() => {
    if (!tapMode) return;
    const onKey = (event: KeyboardEvent) => {
      const target = event.target as Element | null;
      if (target?.closest?.("input, textarea, select, [role='dialog']")) return;
      if (event.key === " " || event.key === "Spacebar") {
        event.preventDefault();
        event.stopPropagation();
        tapMarkStart();
      } else if (event.key.toLowerCase() === "g") {
        event.preventDefault();
        tapEndGap();
      } else if (event.key === "Backspace") {
        event.preventDefault();
        tapStepBack();
      } else if (event.key === "Escape") {
        event.preventDefault();
        setTapMode(false);
      }
    };
    window.addEventListener("keydown", onKey, true);
    return () => window.removeEventListener("keydown", onKey, true);
  }, [tapMode, tapIndex]);
  // #endregion

  // #region Import, Search & AI Actions
  const handleSearchOnline = async (qSong = songQuery, qArtist = artistQuery, qVer = versionQuery) => {
    setBusy("search");
    setError("");
    try {
      const result = await post<LyricSearchResult>("/lyrics/search", {
        song: qSong,
        artist: qArtist,
        version: qVer,
      });
      const editions = lyricCandidates(result);
      const fallbackText = referenceLyrics(result);
      const fallbackList: LyricCandidate[] =
        !editions.length && fallbackText
          ? [
              {
                song: result.song || qSong,
                artist: result.artist || qArtist,
                version: qVer || "检索结果",
                text: fallbackText,
                status: "lyrics_found",
                sources: result.sources || [],
              },
            ]
          : editions;
      setSearchResult(result);
      setCandidates(fallbackList);
      setChosenCandidate(fallbackList.length === 1 ? 0 : null);
      if (fallbackList.length === 1) {
        setImportText(fallbackList[0].text);
      }
    } catch (cause) {
      setError((cause as Error).message);
    } finally {
      setBusy("");
    }
  };

  const handleApplyImportedLyrics = async () => {
    if (!importText.trim()) return;
    setBusy("import");
    setError("");
    try {
      const candidate = chosenCandidate === null ? null : candidates[chosenCandidate];
      const reference = candidate
        ? {
            ...candidate,
            retrieved_text: candidate.text,
            provider: searchResult?.provider || "search",
            retrieved_at: searchResult?.retrieved_at || "",
            text: importText,
            reviewed: trustMaster,
          }
        : { text: importText, sources: [], status: "lyrics_found", reviewed: trustMaster };

      if (/\[\d+:\d/.test(importText)) {
        const next: Project = {
          ...project,
          cues: parseLrc(importText, project.duration).map((c) => ({ ...c, reviewed: trustMaster })),
          reference,
          lyrics_search: undefined,
        };
        commitProject(next, 0);
        setImportOpen(false);
        setMessage("LRC 时间轴歌词已导入并自动保存。");
      } else {
        if (dirtyRef.current) await persistEdits();
        const saved = await post<Project>(`/assets/${asset.id}/lyrics`, {
          text: importText,
          reference,
          trust_master: trustMaster,
        });
        latestProjectRef.current = saved;
        onProjectChange(saved);
        markDirty(false);
        setSelected(0);
        setImportOpen(false);
        setMessage("纯文本歌词已导入！你可以点击「AI 自动打轴」对齐时间，或使用「听歌按键打轴」手动打点。");
      }
    } catch (cause) {
      setError((cause as Error).message);
    } finally {
      setBusy("");
    }
  };

  const handleRunAlign = async () => {
    setBusy("align");
    setError("");
    try {
      const model =
        typeof project.transcription_model === "string"
          ? project.transcription_model
          : project.generator?.model || settings.model || "turbo";
      if (
        !(await preflight([{ id: "align", model_id: model }], {
          label: "AI 歌词音频对齐",
          assetId: asset.id,
          revision: project.revision,
        }))
      ) {
        return;
      }
      const saved = await persistEdits();
      const options =
        alignScope === "current"
          ? { indices: [selected] }
          : alignScope === "role"
            ? { role: saved.cues[selected]?.role || "lead" }
            : alignScope === "uncertain"
              ? {
                  indices: saved.cues.flatMap((item, i) =>
                    ["时间待打点", "对齐待试听", "逐字待校"].includes(timingWarning(item)) ? [i] : [],
                  ),
                }
              : {};
      if ("indices" in options && !options.indices?.length) {
        throw new Error("所选范围内没有需要重新对齐的歌词行");
      }
      const job = await post<Job>(`/assets/${asset.id}/align`, { ...options, trust_master: alignTrusted });
      onJob(job);
      setAlignDialogOpen(false);
      setMessage("已启动 AI 逐字对齐，后台完成后将自动更新歌词轴。");
    } catch (cause) {
      setError((cause as Error).message);
    } finally {
      setBusy("");
    }
  };
  // #endregion

  const timelineRows = useMemo(
    () => lyricTimelineRows(project, expandedTimelineRoles),
    [project, expandedTimelineRoles],
  );
  const reflowPreview = useMemo(() => {
    if (reflowText === null) return null;
    try {
      return { value: reflowCues(project, reflowText), error: "" };
    } catch (cause) {
      return { value: null, error: (cause as Error).message };
    }
  }, [project, reflowText]);

  const currentPlayingCues = activeCues(project.cues, time - settings.lyric_offset);
  const timelineDuration = Math.max(1, project.duration);
  const tickStep = timelineTickStep(timelineDuration, timelineZoom);
  const style = project.subtitle_style || {
    mode: "karaoke" as const,
    layout: "ktv" as const,
    font_size: 48,
    color: "#FFD54F",
    bottom: 110,
    next_line: true,
    countdown: true,
    font_family: "",
  };

  return (
    <section
      className="editor"
      onKeyDown={(event) => {
        if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "z") {
          const target = event.target as Element | null;
          if (target?.closest?.("input, textarea")) return;
          event.preventDefault();
          handleUndoRedo(event.shiftKey);
        } else if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "y") {
          const target = event.target as Element | null;
          if (target?.closest?.("input, textarea")) return;
          event.preventDefault();
          handleUndoRedo(true);
        } else if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "s") {
          event.preventDefault();
          void persistEdits().catch((c) => setError((c as Error).message));
        } else if (event.altKey && (event.key === "ArrowDown" || event.key === "ArrowUp")) {
          event.preventDefault();
          selectCue(selected + (event.key === "ArrowDown" ? 1 : -1));
        }
      }}
    >
      {error && (
        <Alert severity="error" sx={{ mb: 2 }} onClose={() => setError("")}>
          {error}
        </Alert>
      )}
      {message && (
        <Alert severity="success" sx={{ mb: 2 }} onClose={() => setMessage("")}>
          {message}
        </Alert>
      )}
      {activeJob && (
        <Alert severity="info" sx={{ mb: 2 }}>
          正在后台处理：{activeJob.stage || activeJob.title}（可正常播放试听，完成后自动刷新歌词轴）
        </Alert>
      )}

      {tapMode && (
        <Alert
          severity="warning"
          icon={<KeyboardRounded />}
          sx={{ mb: 2 }}
          action={
            <Button color="inherit" size="small" sx={{ whiteSpace: "nowrap" }} onClick={() => setTapMode(false)}>
              完成退出 (Esc)
            </Button>
          }
        >
          <Typography variant="subtitle2">
            听歌按键打轴中（第 {tapIndex + 1} / {project.cues.length} 句）：「
            {project.cues[tapIndex] ? cueText(project.cues[tapIndex]) : "已完成"}」
          </Typography>
          <Stack direction="row" spacing={1} sx={{ mt: 1, flexWrap: "wrap", alignItems: "center" }}>
            <Button size="small" variant="contained" onClick={tapMarkStart}>
              按空格 Space：标记本句开唱
            </Button>
            <Button size="small" variant="outlined" onClick={tapEndGap}>
              按 G：结束上一句留间奏
            </Button>
            <Button size="small" onClick={tapStepBack}>
              按 Backspace：退回上一句重打
            </Button>
          </Stack>
        </Alert>
      )}

      {/* Action Toolbar */}
      <div className="panel lyrics-action-bar">
        <Stack direction="row" sx={{ gap: 1, flexWrap: "wrap", alignItems: "center" }}>
          <Button variant="outlined" size="small" startIcon={<FileUploadOutlined />} onClick={() => setImportOpen(true)}>
            导入 / 搜索歌词
          </Button>
          <Button
            variant="outlined"
            size="small"
            startIcon={<AutoFixHighRounded />}
            disabled={!project.cues.length || Boolean(activeJob)}
            onClick={() => setAlignDialogOpen(true)}
          >
            AI 自动打轴
          </Button>
          <Button
            variant={tapMode ? "contained" : "outlined"}
            size="small"
            startIcon={<KeyboardRounded />}
            disabled={!project.cues.length || Boolean(activeJob)}
            onClick={() => (tapMode ? setTapMode(false) : startTapMode())}
          >
            {tapMode ? "退出按键打轴" : "听歌按键打轴"}
          </Button>
          <Button
            variant="outlined"
            size="small"
            startIcon={<PeopleOutlineRounded />}
            disabled={!project.cues.length || Boolean(activeJob)}
            onClick={() => setSingerDialogOpen(true)}
          >
            男女声与合唱角色
          </Button>
          <Button
            variant="outlined"
            size="small"
            startIcon={<TuneRounded />}
            disabled={!project.cues.length || Boolean(activeJob)}
            onClick={() => setReflowText(project.cues.map(notation).join("\n"))}
          >
            长短重新分句
          </Button>
          <Button variant="outlined" size="small" startIcon={<PaletteOutlined />} onClick={() => setStyleDialogOpen(true)}>
            字幕外观与下载
          </Button>
        </Stack>

        <Stack direction="row" spacing={0.5} sx={{ alignItems: "center" }}>
          <Tooltip title="撤销 (Ctrl+Z)">
            <span>
              <IconButton size="small" disabled={!undoStack.current.length || Boolean(activeJob)} onClick={() => handleUndoRedo(false)}>
                <UndoRounded fontSize="small" />
              </IconButton>
            </span>
          </Tooltip>
          <Tooltip title="重做 (Ctrl+Y)">
            <span>
              <IconButton size="small" disabled={!redoStack.current.length || Boolean(activeJob)} onClick={() => handleUndoRedo(true)}>
                <RedoRounded fontSize="small" />
              </IconButton>
            </span>
          </Tooltip>
          {dirtyRef.current && (
            <Button
              size="small"
              startIcon={<SaveOutlined />}
              disabled={Boolean(activeJob)}
              onClick={() => void persistEdits().catch((c) => setError((c as Error).message))}
            >
              立即保存
            </Button>
          )}
        </Stack>
      </div>

      {/* Main 2-Column Workspace */}
      <div className="editor-grid">
        <div className="editor-preview">
          <Player
            asset={asset}
            project={project}
            settings={settings}
            seek={seek}
            onTime={setTime}
            keyboardEnabled={!tapMode}
            compact
            splitMixer
          />

          {cue && (
            <div className="panel cue-editor">
              <div className="section-heading">
                <Stack direction="row" spacing={1} sx={{ alignItems: "center" }}>
                  <Typography variant="subtitle1">第 {selected + 1} 句歌词</Typography>
                  <Chip
                    size="small"
                    variant="outlined"
                    color={cue.words?.length ? "secondary" : "default"}
                    label={cue.words?.length ? `含逐字卡拉OK时间 (${cue.words.length} 词)` : "整句时间轴"}
                  />
                </Stack>
                <Button
                  size="small"
                  startIcon={<CheckRounded />}
                  variant={cue.reviewed ? "text" : "outlined"}
                  disabled={Boolean(activeJob)}
                  onClick={() => {
                    const nextCues = project.cues.map((item, i) => (i === selected ? { ...item, reviewed: true } : item));
                    const updated = { ...project, cues: nextCues };
                    const nextIdx = nextReviewIndex(nextCues, selected);
                    commitProject(updated, nextIdx >= 0 ? nextIdx : selected);
                    if (nextIdx >= 0) {
                      setSeek({ time: nextCues[nextIdx].start, key: Date.now() });
                    }
                  }}
                >
                  {cue.reviewed ? "已校对（跳下一句）" : "标记已校对并下一句"}
                </Button>
              </div>

              <TextField
                fullWidth
                size="small"
                label="本句歌词文本"
                value={textInput}
                disabled={Boolean(activeJob)}
                error={Boolean(textError)}
                helperText={textError || "直接修改文字即自动保存；需要标假日语假名或拼音请点击下方词块"}
                onChange={(event) => handleTextChange(event.target.value)}
              />

              {/* Visual Ruby / Furigana Editor */}
              <div className="ruby-chip-bar">
                <Stack direction="row" spacing={0.75} sx={{ alignItems: "center", flexWrap: "wrap" }}>
                  <Typography variant="caption" color="text.secondary" sx={{ display: "inline-flex", alignItems: "center", gap: 0.5 }}>
                    <TranslateRounded sx={{ fontSize: 15 }} /> 点击词块添加注音/假名：
                  </Typography>
                  {cue.tokens.map((tok, idx) => (
                    <button
                      key={idx}
                      type="button"
                      className={`ruby-token-chip ${tok.ruby ? "has-ruby" : ""}`}
                      disabled={Boolean(activeJob)}
                      onClick={(e) =>
                        setRubyAnchor({ el: e.currentTarget, tokenIndex: idx, text: tok.text, ruby: tok.ruby || "" })
                      }
                    >
                      {tok.ruby && <small>{tok.ruby}</small>}
                      <span>{tok.text}</span>
                    </button>
                  ))}
                  {cue.tokens.some((t) => lyricCharacters(t.text).length > 1 && !t.ruby) && (
                    <Button
                      size="small"
                      disabled={Boolean(activeJob)}
                      onClick={() => {
                        const expanded = cue.tokens.flatMap((t) =>
                          t.ruby ? [t] : lyricCharacters(t.text).map((ch) => ({ text: ch, ruby: "" })),
                        );
                        updateTokens(expanded);
                      }}
                    >
                      按单字拆开标音
                    </Button>
                  )}
                </Stack>
              </div>

              <div className="option-grid" style={{ marginTop: 14 }}>
                <TextField
                  select
                  size="small"
                  label="演唱角色"
                  value={cue.role || "lead"}
                  disabled={Boolean(activeJob)}
                  onChange={(event) =>
                    updateSelectedCue((curr) => ({
                      ...curr,
                      role: event.target.value as LyricRole,
                      role_source: "manual",
                      singer_id: undefined,
                    }))
                  }
                >
                  {Object.entries(roleLabels).map(([role, label]) => (
                    <MenuItem key={role} value={role}>
                      {label}
                    </MenuItem>
                  ))}
                </TextField>

                {(cue.role === "male" || cue.role === "female") && (
                  <TextField
                    select
                    size="small"
                    label="细分歌手"
                    value={cue.singer_id || ""}
                    disabled={Boolean(activeJob)}
                    onChange={(event) => {
                      const singerId = event.target.value || undefined;
                      const role = cue.role || "male";
                      let nextSingers = project.singers;
                      if (singerId && !project.singers?.[singerId]) {
                        const num = singerId.split("-")[1] || "1";
                        nextSingers = {
                          ...project.singers,
                          [singerId]: { display_name: `${role === "male" ? "男声" : "女声"} ${num}` },
                        };
                      }
                      const updatedCue: Cue = { ...cue, singer_id: singerId, role_source: "manual" };
                      const { value, index } = replaceCue({ ...project, singers: nextSingers }, selected, updatedCue);
                      commitProject(value, index);
                    }}
                  >
                    <MenuItem value="">默认{roleLabels[cue.role]}</MenuItem>
                    {Object.entries(project.singers || {})
                      .filter(([id]) => id.startsWith(`${cue.role}-`))
                      .map(([id, singer]) => (
                        <MenuItem key={id} value={id}>
                          {singer.display_name}
                        </MenuItem>
                      ))}
                    {Array.from({ length: 6 }, (_, i) => `${cue.role}-${i + 1}`)
                      .filter((id) => !project.singers?.[id])
                      .slice(0, 1)
                      .map((id) => (
                        <MenuItem key={id} value={id}>
                          + 新增{roleLabels[cue.role!]} {id.split("-")[1]}
                        </MenuItem>
                      ))}
                  </TextField>
                )}

                <TextField
                  type="number"
                  size="small"
                  label="起唱时间（秒）"
                  value={cue.start}
                  disabled={Boolean(activeJob)}
                  slotProps={{ htmlInput: { min: 0, step: 0.05 } }}
                  onChange={(event) => {
                    const nextStart = Number(event.target.value);
                    if (Number.isFinite(nextStart) && nextStart < cue.end) {
                      updateSelectedCue((curr) => editCue(curr, notation(curr), nextStart, curr.end));
                    }
                  }}
                />

                <TextField
                  type="number"
                  size="small"
                  label="结束时间（秒）"
                  value={cue.end}
                  disabled={Boolean(activeJob)}
                  slotProps={{ htmlInput: { min: 0, step: 0.05 } }}
                  onChange={(event) => {
                    const nextEnd = Number(event.target.value);
                    if (Number.isFinite(nextEnd) && nextEnd > cue.start) {
                      updateSelectedCue((curr) => editCue(curr, notation(curr), curr.start, nextEnd));
                    }
                  }}
                />
              </div>

              <Stack direction="row" spacing={1} sx={{ mt: 1.5, flexWrap: "wrap" }}>
                <Button
                  size="small"
                  variant="outlined"
                  disabled={Boolean(activeJob)}
                  onClick={() => {
                    const stamp = Math.round(time * 100) / 100;
                    const end = Math.max(cue.end, stamp + 0.5);
                    updateSelectedCue((curr) => editCue(curr, notation(curr), stamp, end));
                  }}
                >
                  设为当前播放点起唱 ({formatTime(time)})
                </Button>
                <Button
                  size="small"
                  variant="outlined"
                  disabled={Boolean(activeJob)}
                  onClick={() => {
                    const stamp = Math.round(time * 100) / 100;
                    if (stamp > cue.start + 0.05) {
                      updateSelectedCue((curr) => editCue(curr, notation(curr), curr.start, stamp));
                    }
                  }}
                >
                  设为当前播放点结束 ({formatTime(time)})
                </Button>
              </Stack>

              <WordTimingEditor
                key={`${asset.id}-${selected}`}
                text={notation(cue)}
                start={cue.start}
                end={cue.end}
                words={cue.words}
                blocks={cue.timing_blocks}
                time={time}
                onChange={(timing_blocks: Word[], words: Word[]) =>
                  updateSelectedCue((curr) => ({
                    ...curr,
                    timing_blocks,
                    words,
                    word_timing_source: "manual",
                    alignment: undefined,
                  }))
                }
                onSeek={(target) => setSeek({ time: target, key: Date.now() })}
              />
            </div>
          )}
        </div>

        {/* Right Column: Cue List & Batch Time Shift */}
        <div className="panel lyrics-panel">
          <Stack spacing={1.25} sx={{ mb: 2 }}>
            <Stack direction="row" spacing={1} sx={{ alignItems: "center" }}>
              <TextField
                select
                size="small"
                label="筛选句子"
                value={filter}
                onChange={(event) => setFilter(event.target.value)}
                fullWidth
              >
                <MenuItem value="all">全部歌词（{project.cues.length} 句）</MenuItem>
                <MenuItem value="uncertain">时间轴待核对</MenuItem>
                <MenuItem value="review">尚未确认校对</MenuItem>
                {Object.entries(roleLabels).map(([role, label]) => (
                  <MenuItem key={role} value={role}>
                    仅看：{label}
                  </MenuItem>
                ))}
              </TextField>
              <Tooltip title="在当前播放时间插入新句子">
                <span>
                  <Button
                    variant="outlined"
                    size="small"
                    startIcon={<AddRounded />}
                    disabled={Boolean(activeJob)}
                    sx={{ whiteSpace: "nowrap" }}
                    onClick={() => {
                      try {
                        const role = cue?.role || "lead";
                        const start = Math.round(time * 100) / 100;
                        if (
                          project.cues.some(
                            (item) => rolesConflict(role, item.role) && item.start <= start && start < item.end,
                          )
                        ) {
                          throw new Error("当前播放点已有同角色歌词，请挪到空白处再添加");
                        }
                        const next = project.cues.find((item) => rolesConflict(role, item.role) && item.start > start);
                        const end = Math.min(next?.start ?? project.duration, start + 3);
                        if (end <= start) throw new Error("歌曲末尾空间不足，无法新增歌词");
                        const added: Cue = {
                          start,
                          end,
                          tokens: [{ text: "新歌词", ruby: "" }],
                          reviewed: false,
                          role,
                        };
                        const cues = [...project.cues, added].sort((a, b) => a.start - b.start);
                        commitProject({ ...project, cues }, cues.indexOf(added));
                      } catch (cause) {
                        setError((cause as Error).message);
                      }
                    }}
                  >
                    加一句
                  </Button>
                </span>
              </Tooltip>
            </Stack>

            <details>
              <summary>整体时间平移微调（解决全曲提前或滞后）</summary>
              <Stack direction="row" spacing={1} sx={{ mt: 1, alignItems: "center" }}>
                <TextField
                  select
                  size="small"
                  label="作用范围"
                  value={shiftScope}
                  onChange={(e) => setShiftScope(e.target.value as typeof shiftScope)}
                  sx={{ minWidth: 120 }}
                >
                  <MenuItem value="selected">仅当前选中句</MenuItem>
                  <MenuItem value="after">从本句到结尾</MenuItem>
                  <MenuItem value="all">整首歌全部</MenuItem>
                </TextField>
                <TextField
                  size="small"
                  type="number"
                  label="秒数（负提前/正延后）"
                  value={offset}
                  slotProps={{ htmlInput: { step: 0.1 } }}
                  onChange={(e) => setOffset(Number(e.target.value))}
                />
                <Button
                  variant="outlined"
                  size="small"
                  disabled={Boolean(activeJob) || !project.cues.length}
                  onClick={() => {
                    try {
                      const indices = project.cues
                        .map((_, i) => i)
                        .filter((i) => shiftScope === "all" || (shiftScope === "after" ? i >= selected : i === selected));
                      const moved = shiftCues(project, indices, offset);
                      commitProject(moved, selected);
                    } catch (cause) {
                      setError((cause as Error).message);
                    }
                  }}
                >
                  应用平移
                </Button>
              </Stack>
            </details>
          </Stack>

          {!project.cues.length ? (
            <div className="empty-state small">
              <SubtitlesOutlined sx={{ fontSize: 36, color: "text.secondary" }} />
              <Typography variant="h6">这首歌还没有歌词</Typography>
              <Typography variant="body2" color="text.secondary">
                点击粘贴 LRC / TXT 歌词，或在线检索原版歌词。
              </Typography>
              <Button variant="contained" onClick={() => setImportOpen(true)}>
                导入或搜索歌词
              </Button>
            </div>
          ) : (
            <div className="cue-list">
              {project.cues.map((item, index) => {
                const visible =
                  filter === "all" ||
                  (filter === "review"
                    ? !item.reviewed
                    : filter === "uncertain"
                      ? ["时间待打点", "对齐待试听", "逐字待校"].includes(timingWarning(item))
                      : (item.role || "lead") === filter);
                if (!visible) return null;
                const warn = timingWarning(item);
                return (
                  <div
                    key={index}
                    className={`cue-row ${index === selected ? "selected" : ""} ${
                      currentPlayingCues.includes(item) ? "current" : ""
                    } ${alignmentHighlight(item) ? `alignment-${alignmentHighlight(item)}` : ""}`}
                    style={{ "--cue-color": singerTimelineColor(item, project) } as CSSProperties}
                  >
                    <button type="button" className="cue-content" onClick={() => selectCue(index)}>
                      <span className="cue-time">
                        {String(index + 1).padStart(2, "0")} · {formatTime(item.start)} — {formatTime(item.end)}
                      </span>
                      <span>
                        {item.role && item.role !== "lead" ? `${singerLabel(item, project)} · ` : ""}
                        {cueText(item)}
                      </span>
                      {warn && <span className="cue-word-mark">{warn}</span>}
                    </button>
                    <IconButton
                      size="small"
                      aria-label={`删除第 ${index + 1} 句`}
                      disabled={Boolean(activeJob)}
                      onClick={() => {
                        const nextCues = project.cues.filter((_, i) => i !== index);
                        commitProject({ ...project, cues: nextCues }, Math.min(selected, Math.max(0, nextCues.length - 1)));
                      }}
                    >
                      <DeleteOutlineRounded fontSize="small" />
                    </IconButton>
                  </div>
                );
              })}
            </div>
          )}
        </div>

        {/* Full-Width Multi-lane Lyric Overview */}
        <div className="lyric-overview panel">
          <div className="lyric-timeline-heading">
            <div>
              <Typography variant="subtitle2">全曲时间轴鸟瞰图</Typography>
              <Typography variant="caption" color="text.secondary">
                点击任意色块跳到对应乐句 · 不同颜色代表不同演唱角色
              </Typography>
            </div>
            <div className="lyric-timeline-toolbar">
              <IconButton
                size="small"
                aria-label="缩小时间轴"
                disabled={timelineZoom <= 1}
                onClick={() => setTimelineZoom((z) => Math.max(1, z / 2))}
              >
                <ZoomOutRounded fontSize="small" />
              </IconButton>
              <input
                aria-label="歌词时间轴横向缩放"
                type="range"
                min="0"
                max="4"
                step="1"
                value={Math.log2(timelineZoom)}
                onChange={(e) => setTimelineZoom(2 ** Number(e.target.value))}
              />
              <IconButton
                size="small"
                aria-label="放大时间轴"
                disabled={timelineZoom >= 16}
                onClick={() => setTimelineZoom((z) => Math.min(16, z * 2))}
              >
                <ZoomInRounded fontSize="small" />
              </IconButton>
              <Typography variant="caption" sx={{ minWidth: 28 }}>
                {timelineZoom}×
              </Typography>
              <Tooltip title="定位当前播放位置">
                <IconButton size="small" onClick={() => focusTimelineAt(time)}>
                  <MyLocationRounded fontSize="small" />
                </IconButton>
              </Tooltip>
            </div>
          </div>

          <div className={`lyric-timeline-layout${timelineRows.some((r) => r.childCount) ? " has-singers" : ""}`}>
            <div className="lyric-timeline-labels">
              <span className="lyric-timeline-label-heading">声部</span>
              {timelineRows.map((row) => {
                const sample = project.cues[row.cueIndices[0]];
                const swatch = row.child
                  ? singerTimelineColor(sample, project)
                  : project.role_colors?.[row.role] || roleColors[row.role] || "#B8CCD4";
                const labelNode = (
                  <>
                    <i style={{ background: swatch }} />
                    <span className="lyric-timeline-label-name">{row.label}</span>
                  </>
                );
                return row.childCount ? (
                  <button
                    key={row.id}
                    type="button"
                    className="lyric-timeline-label lyric-timeline-label-toggle"
                    onClick={() =>
                      setExpandedTimelineRoles((prev) =>
                        prev.includes(row.role) ? prev.filter((r) => r !== row.role) : [...prev, row.role],
                      )
                    }
                  >
                    {labelNode}
                    <span className="lyric-timeline-label-count">{row.childCount}</span>
                    <span className="lyric-timeline-chevron">{expandedTimelineRoles.includes(row.role) ? "▾" : "▸"}</span>
                  </button>
                ) : (
                  <div key={row.id} className={`lyric-timeline-label${row.child ? " child" : ""}`}>
                    {labelNode}
                  </div>
                );
              })}
            </div>

            <div
              className="lyric-timeline-scroll"
              ref={timelineScroll}
              onWheel={() => {
                timelineFollowPausedUntil.current = Date.now() + 3000;
              }}
              onPointerDown={() => {
                timelineFollowPausedUntil.current = Date.now() + 3000;
              }}
            >
              <div
                className="lyric-timeline"
                style={{ width: `${timelineZoom * 100}%`, height: 34 + Math.max(1, timelineRows.length) * 42 }}
              >
                {timelineRows.map((row, idx) => (
                  <div key={row.id} className="lyric-timeline-lane" style={{ top: 34 + idx * 42 }} />
                ))}
                {Array.from({ length: Math.floor(timelineDuration / tickStep) + 1 }, (_, i) => i * tickStep).map(
                  (tick) => (
                    <div key={tick} className="lyric-timeline-tick" style={{ left: `${(tick / timelineDuration) * 100}%` }}>
                      <span>{formatTime(tick)}</span>
                    </div>
                  ),
                )}
                {timelineRows.flatMap((row, lane) =>
                  row.cueIndices.map((idx) => {
                    const item = project.cues[idx];
                    return (
                      <Tooltip
                        key={`${row.id}-${idx}`}
                        arrow
                        title={`${singerLabel(item, project)} · ${formatTime(item.start)}–${formatTime(item.end)} · ${cueText(item)}`}
                      >
                        <button
                          type="button"
                          className={`lyric-timeline-segment${currentPlayingCues.includes(item) ? " playing" : ""}${
                            alignmentHighlight(item) ? ` alignment-${alignmentHighlight(item)}` : ""
                          }`}
                          aria-pressed={idx === selected}
                          onClick={() => selectCue(idx)}
                          style={
                            {
                              left: `${(item.start / timelineDuration) * 100}%`,
                              width: `${((item.end - item.start) / timelineDuration) * 100}%`,
                              top: 40 + lane * 42,
                              "--cue-color": singerTimelineColor(item, project),
                            } as CSSProperties
                          }
                        >
                          <span className="lyric-timeline-segment-text">{cueText(item)}</span>
                        </button>
                      </Tooltip>
                    );
                  }),
                )}
                <div className="lyric-timeline-cursor" style={{ left: `${(time / timelineDuration) * 100}%` }} />
              </div>
            </div>
          </div>
        </div>
      </div>

      {/* Popover: Visual Ruby Reading Editor */}
      <Popover
        open={Boolean(rubyAnchor)}
        anchorEl={rubyAnchor?.el}
        onClose={() => setRubyAnchor(null)}
        anchorOrigin={{ vertical: "top", horizontal: "center" }}
        transformOrigin={{ vertical: "bottom", horizontal: "center" }}
      >
        {rubyAnchor && cue && (
          <Stack spacing={1.5} sx={{ p: 2, minWidth: 260 }}>
            <Typography variant="subtitle2">为「{rubyAnchor.text}」设置头顶注音</Typography>
            <TextField
              autoFocus
              size="small"
              label="假名 / 罗马音 / 拼音"
              placeholder="留空则清除注音"
              value={rubyAnchor.ruby}
              onChange={(e) => setRubyAnchor({ ...rubyAnchor, ruby: e.target.value })}
              onKeyDown={(e) => {
                if (e.key === "Enter") {
                  e.preventDefault();
                  const next = cue.tokens.map((t, i) =>
                    i === rubyAnchor.tokenIndex ? { ...t, ruby: rubyAnchor.ruby.trim() } : t,
                  );
                  updateTokens(next);
                  setRubyAnchor(null);
                }
              }}
            />
            <Stack direction="row" spacing={1} sx={{ justifyContent: "flex-end" }}>
              {rubyAnchor.ruby && (
                <Button
                  size="small"
                  color="inherit"
                  onClick={() => {
                    const next = cue.tokens.map((t, i) => (i === rubyAnchor.tokenIndex ? { ...t, ruby: "" } : t));
                    updateTokens(next);
                    setRubyAnchor(null);
                  }}
                >
                  清除注音
                </Button>
              )}
              <Button
                size="small"
                variant="contained"
                onClick={() => {
                  const next = cue.tokens.map((t, i) =>
                    i === rubyAnchor.tokenIndex ? { ...t, ruby: rubyAnchor.ruby.trim() } : t,
                  );
                  updateTokens(next);
                  setRubyAnchor(null);
                }}
              >
                确定
              </Button>
            </Stack>
          </Stack>
        )}
      </Popover>

      {/* Dialog: Import / Online Lyrics Search */}
      <Dialog open={importOpen} onClose={() => !busy && setImportOpen(false)} maxWidth="md" fullWidth>
        <DialogTitle>导入或在线搜索歌词</DialogTitle>
        <DialogContent>
          <Tabs value={importTab} onChange={(_, v) => setImportTab(v)} sx={{ mb: 2 }}>
            <Tab value="paste" label="粘贴 LRC / 纯文本文件" />
            <Tab value="online" label="联网检索原版歌词" />
          </Tabs>

          {importTab === "online" ? (
            <Stack spacing={2}>
              {capabilities.online_lyrics === false ? (
                <Alert
                  severity="warning"
                  action={
                    <Button
                      color="inherit"
                      size="small"
                      onClick={() => {
                        setImportOpen(false);
                        onOpenSettings();
                      }}
                    >
                      去设置配置 API
                    </Button>
                  }
                >
                  尚未配置在线歌词检索服务的 API Key。你可以直接切到「粘贴 LRC / 纯文本文件」手动粘贴，或前往设置配置。
                </Alert>
              ) : (
                <>
                  <Stack direction={{ xs: "column", sm: "row" }} spacing={1}>
                    <TextField
                      size="small"
                      label="歌曲名称"
                      value={songQuery}
                      onChange={(e) => setSongQuery(e.target.value)}
                      fullWidth
                    />
                    <TextField
                      size="small"
                      label="歌手 / 原唱（可选）"
                      value={artistQuery}
                      onChange={(e) => setArtistQuery(e.target.value)}
                      fullWidth
                    />
                    <TextField
                      size="small"
                      label="版本说明（如 TV size）"
                      value={versionQuery}
                      onChange={(e) => setVersionQuery(e.target.value)}
                      fullWidth
                    />
                    <Button
                      variant="contained"
                      startIcon={busy === "search" ? <CircularProgress size={16} color="inherit" /> : <SearchRounded />}
                      disabled={Boolean(busy) || !songQuery.trim()}
                      onClick={() => void handleSearchOnline()}
                      sx={{ whiteSpace: "nowrap" }}
                    >
                      搜索
                    </Button>
                  </Stack>

                  {candidates.map((cand, idx) => (
                    <div className="lyric-candidate" key={idx}>
                      <Stack direction="row" sx={{ justifyContent: "space-between", alignItems: "center", gap: 1, flexWrap: "wrap" }}>
                        <div>
                          <Typography variant="subtitle2">
                            {cand.song} {cand.artist ? `· ${cand.artist}` : ""} {cand.version ? `(${cand.version})` : ""}
                          </Typography>
                          {cand.sources?.length > 0 && (
                            <Stack direction="row" spacing={1} sx={{ flexWrap: "wrap", mt: 0.25 }}>
                              {cand.sources.slice(0, 3).map((src, sIdx) => (
                                <Typography
                                  key={sIdx}
                                  variant="caption"
                                  component="a"
                                  href={src.url}
                                  target="_blank"
                                  rel="noreferrer"
                                >
                                  来源：{src.title || src.url}
                                </Typography>
                              ))}
                            </Stack>
                          )}
                        </div>
                        <Stack direction="row" spacing={1}>
                          <Button
                            size="small"
                            variant="outlined"
                            onClick={() => {
                              setChosenCandidate(idx);
                              setImportText(cand.text);
                              setImportTab("paste");
                            }}
                          >
                            填入编辑框微调
                          </Button>
                          <Button
                            size="small"
                            variant={chosenCandidate === idx ? "contained" : "outlined"}
                            onClick={() => {
                              setChosenCandidate(idx);
                              setImportText(cand.text);
                            }}
                          >
                            {chosenCandidate === idx ? "已选中此版本" : "选中此版本"}
                          </Button>
                        </Stack>
                      </Stack>
                      <Typography
                        variant="body2"
                        color="text.secondary"
                        sx={{ whiteSpace: "pre-line", mt: 1, maxHeight: 160, overflowY: "auto", pr: 1 }}
                      >
                        {cand.text}
                      </Typography>
                    </div>
                  ))}
                  {searchResult && searchResult.status !== "lyrics_found" && (
                    <Alert severity="info">未检索到可直接使用的完整歌词，请调整歌名或直接粘贴歌词文本。</Alert>
                  )}
                </>
              )}
            </Stack>
          ) : (
            <Stack spacing={2}>
              <Stack direction="row" sx={{ justifyContent: "space-between", alignItems: "center", flexWrap: "wrap" }}>
                <Typography variant="body2" color="text.secondary">
                  支持带 `[00:12.34]` 时间标签的 LRC，或每行一句的纯文本歌词。
                </Typography>
                <Button size="small" startIcon={<FileUploadOutlined />} onClick={() => lyricFileRef.current?.click()}>
                  从本地读取 .lrc / .txt
                </Button>
                <input
                  ref={lyricFileRef}
                  hidden
                  type="file"
                  accept=".txt,.lrc,text/plain"
                  onChange={async (e) => {
                    const f = e.target.files?.[0];
                    e.target.value = "";
                    if (!f) return;
                    if (f.size > 128000) {
                      setError("歌词文件请控制在 128 KB 以内");
                      return;
                    }
                    setImportText((await f.text()).replace(/^\uFEFF/, ""));
                  }}
                />
              </Stack>

              <TextField
                multiline
                minRows={7}
                maxRows={14}
                placeholder="在此粘贴歌词文本或 LRC…"
                value={importText}
                onChange={(e) => setImportText(e.target.value)}
              />

              {!importText.includes("[0") && importText.trim() && (
                <Stack direction="row" spacing={1.5} sx={{ alignItems: "center", flexWrap: "wrap" }}>
                  <TextField
                    size="small"
                    type="number"
                    label="每句字数上限"
                    value={lineLimit}
                    sx={{ width: 130 }}
                    slotProps={{ htmlInput: { min: 6, max: 60 } }}
                    onChange={(e) => setLineLimit(Number(e.target.value))}
                  />
                  <Button
                    size="small"
                    variant="outlined"
                    onClick={() => {
                      try {
                        setImportText(wrapLyrics(importText, lineLimit));
                      } catch (c) {
                        setError((c as Error).message);
                      }
                    }}
                  >
                    长句自动折行
                  </Button>
                  <FormControlLabel
                    control={<Checkbox checked={trustMaster} onChange={(_, v) => setTrustMaster(v)} />}
                    label="歌词文字已核对无误（全部标记为已校对）"
                  />
                </Stack>
              )}
            </Stack>
          )}
        </DialogContent>
        <DialogActions>
          <Button disabled={Boolean(busy)} onClick={() => setImportOpen(false)}>
            取消
          </Button>
          <Button
            variant="contained"
            disabled={Boolean(busy) || !importText.trim()}
            onClick={() => void handleApplyImportedLyrics()}
          >
            {project.cues.length > 0 ? "替换当前工程歌词" : "导入到工程"}
          </Button>
        </DialogActions>
      </Dialog>

      {/* Dialog: AI Forced Alignment */}
      <Dialog open={alignDialogOpen} onClose={() => !busy && setAlignDialogOpen(false)} maxWidth="xs" fullWidth>
        <DialogTitle>AI 自动歌词打轴</DialogTitle>
        <DialogContent>
          <Stack spacing={2} sx={{ pt: 1 }}>
            <Typography variant="body2" color="text.secondary">
              使用本地语音模型将文字与演唱音频逐词对齐，自动生成卡拉 OK 扫字时间。
            </Typography>
            <TextField
              select
              size="small"
              label="对齐范围"
              value={alignScope}
              onChange={(e) => setAlignScope(e.target.value as typeof alignScope)}
            >
              <MenuItem value="all">全曲所有歌词</MenuItem>
              <MenuItem value="uncertain">仅未打点或低置信度的句子</MenuItem>
              <MenuItem value="current">仅当前选中的第 {selected + 1} 句</MenuItem>
              <MenuItem value="role">仅当前角色（{roleLabels[cue?.role || "lead"]}）</MenuItem>
            </TextField>
            <FormControlLabel
              control={<Checkbox checked={alignTrusted} onChange={(_, v) => setAlignTrusted(v)} />}
              label="歌词无错漏字（使用宽松匹配窗口）"
            />
          </Stack>
        </DialogContent>
        <DialogActions>
          <Button disabled={Boolean(busy)} onClick={() => setAlignDialogOpen(false)}>
            取消
          </Button>
          <Button variant="contained" disabled={Boolean(busy)} onClick={() => void handleRunAlign()}>
            开始对齐
          </Button>
        </DialogActions>
      </Dialog>

      {/* Dialog: Singer Roles & Colors */}
      <Dialog open={singerDialogOpen} onClose={() => !busy && setSingerDialogOpen(false)} maxWidth="sm" fullWidth>
        <DialogTitle>男女声与合唱角色管理</DialogTitle>
        <DialogContent>
          <Stack spacing={2.5} sx={{ pt: 1 }}>
            <div>
              <Typography variant="subtitle2" sx={{ mb: 1 }}>
                AI 自动识别每句演唱角色
              </Typography>
              <Stack direction={{ xs: "column", sm: "row" }} spacing={1.5}>
                <TextField
                  select
                  size="small"
                  label="识别方式"
                  value={singerMode}
                  onChange={(e) => setSingerMode(e.target.value as typeof singerMode)}
                  fullWidth
                >
                  <MenuItem value="gender">区分男声 / 女声 / 合唱（推荐）</MenuItem>
                  <MenuItem value="voices">多人同性音色聚类（实验）</MenuItem>
                  <MenuItem value="references">Sony BYOL 参考声纹库匹配</MenuItem>
                </TextField>
                <Button
                  variant="contained"
                  disabled={Boolean(busy) || Boolean(activeJob)}
                  sx={{ whiteSpace: "nowrap" }}
                  onClick={async () => {
                    setBusy("singers");
                    setError("");
                    try {
                      if (
                        singerMode !== "references" &&
                        (!project.stems?.male || !project.stems?.female) &&
                        !(await preflight([{ id: "separate", model_id: "gender" }], {
                          label: "识别男女声角色",
                          assetId: asset.id,
                          revision: project.revision,
                        }))
                      ) {
                        return;
                      }
                      await persistEdits();
                      onJob(await post<Job>(`/assets/${asset.id}/singers`, { mode: singerMode }));
                      setSingerDialogOpen(false);
                      setMessage("正在后台识别演唱者角色，完成后将自动着色。");
                    } catch (c) {
                      setError((c as Error).message);
                    } finally {
                      setBusy("");
                    }
                  }}
                >
                  开始识别
                </Button>
              </Stack>
            </div>

            {Object.keys(project.singers || {}).length > 0 && (
              <div>
                <Typography variant="subtitle2" sx={{ mb: 1 }}>
                  自定义歌手名称与字幕代表色
                </Typography>
                <Stack spacing={1}>
                  {Object.entries(project.singers || {}).map(([id, singer]) => (
                    <Stack key={id} direction="row" spacing={1.5} sx={{ alignItems: "center" }}>
                      <TextField
                        size="small"
                        label={id}
                        value={singer.display_name}
                        fullWidth
                        onChange={(e) =>
                          commitProject({
                            ...project,
                            singers: { ...project.singers, [id]: { ...singer, display_name: e.target.value } },
                          })
                        }
                      />
                      <TextField
                        size="small"
                        type="color"
                        label="颜色"
                        value={
                          singer.color ||
                          singerTimelineColor(
                            {
                              start: 0,
                              end: 1,
                              tokens: [],
                              reviewed: false,
                              role: id.startsWith("male") ? "male" : "female",
                              singer_id: id,
                            },
                            project,
                          )
                        }
                        sx={{ width: 90 }}
                        onChange={(e) =>
                          commitProject({
                            ...project,
                            singers: { ...project.singers, [id]: { ...singer, color: e.target.value } },
                          })
                        }
                      />
                    </Stack>
                  ))}
                </Stack>
              </div>
            )}
          </Stack>
        </DialogContent>
        <DialogActions>
          <Button onClick={() => setSingerDialogOpen(false)}>完成</Button>
        </DialogActions>
      </Dialog>

      {/* Dialog: Subtitle Appearance & Subtitle File Export */}
      <Dialog open={styleDialogOpen} onClose={() => setStyleDialogOpen(false)} maxWidth="sm" fullWidth>
        <DialogTitle>字幕外观样式与字幕下载</DialogTitle>
        <DialogContent>
          <Stack spacing={2.5} sx={{ pt: 1 }}>
            <div className="option-grid">
              <TextField
                select
                size="small"
                label="高亮跟唱方式"
                value={style.mode}
                onChange={(e) =>
                  commitProject({ ...project, subtitle_style: { ...style, mode: e.target.value as typeof style.mode } })
                }
              >
                <MenuItem value="karaoke">逐字扫色卡拉 OK</MenuItem>
                <MenuItem value="sweep">整句匀速扫色</MenuItem>
                <MenuItem value="static">整句静态高亮</MenuItem>
              </TextField>

              <TextField
                select
                size="small"
                label="画面排版"
                value={style.layout || "ktv"}
                onChange={(e) =>
                  commitProject({
                    ...project,
                    subtitle_style: { ...style, layout: e.target.value as "center" | "ktv" },
                  })
                }
              >
                <MenuItem value="ktv">传统 KTV 上下双行交替</MenuItem>
                <MenuItem value="center">底部居中字幕</MenuItem>
              </TextField>

              <TextField
                size="small"
                type="number"
                label="字号大小"
                value={style.font_size}
                slotProps={{ htmlInput: { min: 24, max: 80 } }}
                onChange={(e) =>
                  commitProject({ ...project, subtitle_style: { ...style, font_size: Number(e.target.value) } })
                }
              />

              <TextField
                size="small"
                type="color"
                label="主唱扫字颜色"
                value={style.color}
                onChange={(e) => commitProject({ ...project, subtitle_style: { ...style, color: e.target.value } })}
              />

              <TextField
                select
                size="small"
                label="字幕字体"
                value={style.font_family || ""}
                slotProps={{ select: { displayEmpty: true }, inputLabel: { shrink: true } }}
                onChange={(e) => commitProject({ ...project, subtitle_style: { ...style, font_family: e.target.value } })}
              >
                <MenuItem value="">按语言自动匹配最佳字体</MenuItem>
                {fonts.map((f) => (
                  <MenuItem key={f} value={f}>
                    {f}
                  </MenuItem>
                ))}
              </TextField>
            </div>

            <Stack direction="row" sx={{ flexWrap: "wrap" }}>
              <FormControlLabel
                control={
                  <Checkbox
                    checked={style.next_line}
                    onChange={(_, checked) =>
                      commitProject({ ...project, subtitle_style: { ...style, next_line: checked } })
                    }
                  />
                }
                label="提前预告下一句歌词"
              />
              <FormControlLabel
                control={
                  <Checkbox
                    checked={Boolean(style.show_chords)}
                    disabled={!project.harmony}
                    onChange={(_, checked) =>
                      commitProject({ ...project, subtitle_style: { ...style, show_chords: checked } })
                    }
                  />
                }
                label={project.harmony ? "在歌词上方显示和弦标记" : "显示和弦（需先在练唱页分析和弦）"}
              />
            </Stack>

            <div className="divider-line" />

            <div>
              <Typography variant="subtitle2" sx={{ mb: 1 }}>
                单独下载外挂字幕文件
              </Typography>
              <Stack direction="row" spacing={1}>
                {(["ass", "lrc", "srt"] as const).map((fmt) => (
                  <Button
                    key={fmt}
                    variant="outlined"
                    size="small"
                    startIcon={<DownloadRounded />}
                    disabled={!project.cues.length}
                    onClick={async () => {
                      try {
                        if (dirtyRef.current) await persistEdits();
                        await downloadSubtitles(asset.id, fmt);
                      } catch (c) {
                        setError((c as Error).message);
                      }
                    }}
                  >
                    下载 .{fmt.toUpperCase()}
                  </Button>
                ))}
              </Stack>
            </div>
          </Stack>
        </DialogContent>
        <DialogActions>
          <Button onClick={() => setStyleDialogOpen(false)}>完成</Button>
        </DialogActions>
      </Dialog>

      {/* Dialog: Reflow Line Lengths */}
      <Dialog open={reflowText !== null} onClose={() => setReflowText(null)} maxWidth="md" fullWidth>
        <DialogTitle>重新调整句子长短</DialogTitle>
        <DialogContent>
          <Stack spacing={2} sx={{ pt: 1 }}>
            <Typography variant="body2" color="text.secondary">
              可增删换行调整每屏歌词长度，自动保留已有的逐字时间轴、角色与注音（已标注读音的词块以 `&#123;词|读音&#125;` 形式完整保留）。
            </Typography>
            <TextField
              multiline
              minRows={6}
              maxRows={12}
              value={reflowText || ""}
              onChange={(e) => setReflowText(e.target.value)}
            />
            <Stack direction="row" spacing={1.5} sx={{ alignItems: "center" }}>
              <TextField
                size="small"
                type="number"
                label="每句字数上限"
                value={lineLimit}
                sx={{ width: 130 }}
                slotProps={{ htmlInput: { min: 6, max: 60 } }}
                onChange={(e) => setLineLimit(Number(e.target.value))}
              />
              <Button
                variant="outlined"
                size="small"
                onClick={() => {
                  try {
                    setReflowText(wrapLyrics(reflowText || "", lineLimit));
                  } catch (c) {
                    setError((c as Error).message);
                  }
                }}
              >
                一键均匀折行
              </Button>
              <Typography variant="caption" color="text.secondary">
                {project.cues.length} 句 → {reflowPreview?.value?.cues.length ?? "—"} 句
              </Typography>
            </Stack>
            {reflowPreview?.error && <Alert severity="error">{reflowPreview.error}</Alert>}
          </Stack>
        </DialogContent>
        <DialogActions>
          <Button onClick={() => setReflowText(null)}>取消</Button>
          <Button
            variant="contained"
            disabled={!reflowPreview?.value}
            onClick={() => {
              if (!reflowPreview?.value) return;
              commitProject(reflowPreview.value, 0);
              setReflowText(null);
            }}
          >
            应用新分句
          </Button>
        </DialogActions>
      </Dialog>
    </section>
  );
}
// #endregion

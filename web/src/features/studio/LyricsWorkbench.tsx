import { useEffect, useMemo, useRef, useState, type CSSProperties } from "react";
import {
  Alert,
  Button,
  Chip,
  CircularProgress,
  IconButton,
  MenuItem,
  Popover,
  Stack,
  TextField,
  Tooltip,
  Typography,
} from "@mui/material";
import {
  AddRounded,
  AutoFixHighRounded,
  CheckRounded,
  DeleteOutlineRounded,
  FileUploadOutlined,
  KeyboardRounded,
  MyLocationRounded,
  PaletteOutlined,
  PeopleOutlineRounded,
  RedoRounded,
  SaveOutlined,
  SubtitlesOutlined,
  TranslateRounded,
  TuneRounded,
  UndoRounded,
  ZoomInRounded,
  ZoomOutRounded,
} from "@mui/icons-material";
import { api, put } from "../../api";
import type { Preflight } from "../../capabilities";
import { activeEditorJob, describeCompletedEditorJob } from "../../jobs";
import {
  HARMONY_TIMELINE_COLOR,
  activeCues,
  alignmentHighlight,
  confirmCue,
  cueNeedsReview,
  cueText,
  editCue,
  formatCueRange,
  formatTime,
  isHarmonyCue,
  lyricCharacters,
  notation,
  replaceCue,
  retuneCue,
  roleColors,
  roleLabels,
  rolesConflict,
  shiftCues,
  singerLabel,
  singerTimelineColor,
  timingWarning,
} from "../../lyrics";
import "../../lyrics.css";
import Player from "../../Player";
import {
  DEFAULT_MIX_SETTINGS,
  type Asset,
  type Cue,
  type Job,
  type LyricRole,
  type Project,
  type Settings,
  type StudioCapabilities,
  type Token,
  type Word,
  type WorkspaceTask,
} from "../../types";
import {
  nextReviewIndex,
  projectEdits,
  rememberSong,
  rememberView,
  songView,
  type EditActions,
} from "../../workspace";
import LyricsDialogs from "./LyricsDialogs";
import { lyricTimelineRows, timelineFollowScrollLeft, timelineScrollLeft, timelineTickStep } from "./timelineView";
import WordTimingEditor from "./WordTimingEditor";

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
      const idx = project.cues.findIndex((c) => cueNeedsReview(c));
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
  const [message, setMessageState] = useState("");
  const [messageSeverity, setMessageSeverity] = useState<"success" | "info" | "warning">("success");
  const [trackedJobId, setTrackedJobId] = useState("");

  const setMessage = (next: string, severity: "success" | "info" | "warning" = "success") => {
    setMessageState(next);
    setMessageSeverity(severity);
  };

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

  // Dialog open triggers
  const [importOpen, setImportOpen] = useState(initialTask === "import" || Boolean(project.lyrics_search));
  const [alignDialogOpen, setAlignDialogOpen] = useState(false);
  const [singerDialogOpen, setSingerDialogOpen] = useState(false);
  const [styleDialogOpen, setStyleDialogOpen] = useState(false);
  const [reflowText, setReflowText] = useState<string | null>(null);

  const editorGridRef = useRef<HTMLDivElement>(null);
  const cueListRef = useRef<HTMLDivElement>(null);
  const cueListFollowPausedUntil = useRef(0);
  const timelineScroll = useRef<HTMLDivElement>(null);
  const timelineFollowPausedUntil = useRef(0);
  const [startDraft, setStartDraft] = useState("");
  const [endDraft, setEndDraft] = useState("");
  const undoStack = useRef<Project[]>([]);
  const redoStack = useRef<Project[]>([]);
  const dirtyRef = useRef(false);
  const savingRef = useRef(false);
  const latestProjectRef = useRef(project);
  const latestAssetIdRef = useRef(asset.id);
  const mountedRef = useRef(true);
  const timeRef = useRef(time);

  latestProjectRef.current = project;
  latestAssetIdRef.current = asset.id;
  timeRef.current = time;

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
    };
  }, []);

  const activeJob = activeEditorJob(jobs, asset.id);
  const trackedJob = trackedJobId ? jobs.find((j) => j.id === trackedJobId) : undefined;
  const pendingJob =
    activeJob || (trackedJob && (trackedJob.status === "queued" || trackedJob.status === "running") ? trackedJob : undefined);
  const cue = project.cues[selected];

  useEffect(() => {
    setTrackedJobId("");
    setMessageState("");
    setError("");
  }, [asset.id]);

  useEffect(() => {
    if (activeJob && !trackedJobId) {
      setTrackedJobId(activeJob.id);
    }
  }, [activeJob?.id, trackedJobId]);

  // Transition live background job state into concrete completion or failure feedback.
  useEffect(() => {
    if (!trackedJob || trackedJob.status === "queued" || trackedJob.status === "running") return;
    setTrackedJobId("");
    const targetAssetId = asset.id;
    if (trackedJob.status === "completed" || trackedJob.status === "review") {
      void (async () => {
        try {
          const fresh = await api<Project>(`/assets/${targetAssetId}/project`);
          if (!mountedRef.current || latestAssetIdRef.current !== targetAssetId) return;
          if (!dirtyRef.current && !savingRef.current) {
            latestProjectRef.current = fresh;
            onProjectChange(fresh);
          }
          const summary = describeCompletedEditorJob(trackedJob, fresh);
          setMessage(summary.text, summary.severity);
        } catch (cause) {
          if (mountedRef.current && latestAssetIdRef.current === targetAssetId) {
            setError((cause as Error).message);
          }
        }
      })();
    } else if (trackedJob.status === "cancelled") {
      setMessage("后台处理已取消。", "info");
    } else {
      setError(trackedJob.error || "后台处理失败，请重试。");
    }
  }, [trackedJob?.id, trackedJob?.status, asset.id]);

  useEffect(() => {
    if (!message || messageSeverity !== "success") return;
    const timer = window.setTimeout(() => setMessageState(""), 8000);
    return () => window.clearTimeout(timer);
  }, [message, messageSeverity]);

  const handleJob = (launched: Job) => {
    setTrackedJobId(launched.id);
    setMessageState("");
    setError("");
    onJob(launched);
  };

  // Sync textInput and inline time drafts whenever selected cue or external project revision changes.
  useEffect(() => {
    const current = project.cues[selected];
    setTextInput(current ? notation(current) : "");
    setStartDraft(current ? String(Math.round(current.start * 100) / 100) : "");
    setEndDraft(current ? String(Math.round(current.end * 100) / 100) : "");
    setTextError("");
  }, [selected, cue?.start, cue?.end, project.revision, project.cues.length]);

  // Keep right-hand cue panel bounded to the video player height so cues scroll instead of stretching the page.
  useEffect(() => {
    const grid = editorGridRef.current;
    if (!grid || typeof ResizeObserver === "undefined") return;
    const playerEl = grid.querySelector(".editor-preview > .player") as HTMLElement | null;
    if (!playerEl) return;
    const syncHeight = () => {
      const height = Math.round(playerEl.getBoundingClientRect().height);
      if (height >= 260) {
        grid.style.setProperty("--editor-preview-height", `${height}px`);
      }
    };
    syncHeight();
    const observer = new ResizeObserver(syncHeight);
    observer.observe(playerEl);
    return () => observer.disconnect();
  }, [asset.id]);

  const scrollCueIntoView = (index: number, mode: "nearest" | "follow" = "nearest") => {
    const container = cueListRef.current;
    if (!container) return;
    const row = container.querySelector(`[data-cue-index="${index}"]`) as HTMLElement | null;
    if (!row) return;
    const containerRect = container.getBoundingClientRect();
    const rowRect = row.getBoundingClientRect();
    const useRects = containerRect.height > 0 && rowRect.height > 0;
    const rowTop = useRects
      ? rowRect.top - containerRect.top + container.scrollTop
      : row.offsetTop - container.offsetTop;
    const rowHeight = useRects ? rowRect.height : row.offsetHeight;
    const rowBottom = rowTop + rowHeight;
    const viewTop = container.scrollTop;
    const viewHeight = useRects ? containerRect.height : container.clientHeight;
    const viewBottom = viewTop + viewHeight;
    const scrollToTop = (top: number) => {
      const clamped = Math.max(0, top);
      if (typeof container.scrollTo === "function") {
        container.scrollTo({ top: clamped, behavior: "smooth" });
      } else {
        container.scrollTop = clamped;
      }
    };
    if (mode === "follow") {
      const comfortTop = viewTop + Math.min(48, viewHeight * 0.14);
      const comfortBottom = viewBottom - Math.min(80, viewHeight * 0.24);
      if (rowTop < comfortTop || rowBottom > comfortBottom) {
        scrollToTop(rowTop - Math.round(viewHeight * 0.28));
      }
      return;
    }
    if (rowTop < viewTop + 8) {
      scrollToTop(rowTop - 8);
    } else if (rowBottom > viewBottom - 8) {
      scrollToTop(rowBottom - viewHeight + 8);
    }
  };

  // Scroll only the cue list container to keep the selected cue in view.
  useEffect(() => {
    scrollCueIntoView(selected, "nearest");
  }, [selected, filter]);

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

  const applySingleCueTiming = (
    index: number,
    change: { start?: number; end?: number; shift?: number; reviewed?: boolean },
    advanceNext = false,
  ) => {
    if (activeJob || !project.cues[index]) return;
    try {
      const result = retuneCue(project, index, change);
      let nextIdx = result.index;
      if (advanceNext) {
        const afterVisible = visibleCueIndices.find((i) => i > result.index);
        nextIdx = afterVisible ?? Math.min(result.index + 1, result.value.cues.length - 1);
      }
      commitProject(result.value, nextIdx);
    } catch (cause) {
      setError((cause as Error).message);
    }
  };

  const markSelectedCue = (mode: "start" | "end" | "next") => {
    if (activeJob || !cue) return;
    const stamp = Math.round(timeRef.current * 100) / 100;
    if (mode === "end") {
      applySingleCueTiming(selected, { end: stamp, reviewed: true });
    } else {
      applySingleCueTiming(selected, { start: stamp, reviewed: true }, mode === "next");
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
      word_timing_source: undefined,
      alignment: undefined,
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

  const matchesFilter = (item: Cue, currentFilter = filter) => {
    const harmony = isHarmonyCue(item);
    if (currentFilter === "all") return true;
    if (currentFilter === "review") return cueNeedsReview(item);
    if (currentFilter === "uncertain") return ["时间待打点", "对齐待试听", "逐字待校"].includes(timingWarning(item));
    if (currentFilter === "harmony") return harmony;
    return !(harmony && item.role_source !== "manual") && (item.role || "lead") === currentFilter;
  };

  const visibleCueIndices = useMemo(
    () => project.cues.flatMap((item, index) => (matchesFilter(item, filter) ? [index] : [])),
    [project.cues, filter],
  );

  const handleConfirmCue = (index: number, shouldSeek = false) => {
    const target = project.cues[index];
    if (activeJob || !target) return;
    const needsConfirm = cueNeedsReview(target);
    const nextCues = needsConfirm
      ? project.cues.map((c, i) => (i === index ? confirmCue(c) : c))
      : project.cues;
    const nextInFilter = nextReviewIndex(
      nextCues,
      index,
      (item) => matchesFilter(item, filter) && cueNeedsReview(item),
    );
    const nextAny = nextInFilter >= 0 ? nextInFilter : nextReviewIndex(nextCues, index, cueNeedsReview);
    const nextIdx = nextAny >= 0 ? nextAny : index;

    if (!needsConfirm) {
      selectCue(nextIdx, shouldSeek);
      return;
    }

    const hadUnsavedEdits = dirtyRef.current;
    commitProject({ ...project, cues: nextCues }, nextIdx);
    if (shouldSeek && nextIdx !== index) {
      setSeek({ time: nextCues[nextIdx].start, key: Date.now() });
    }
    if (hadUnsavedEdits) {
      void (async () => {
        try {
          const saved = await persistEdits();
          if (saved.cues[index] && cueNeedsReview(saved.cues[index])) {
            const patched = {
              ...saved,
              cues: saved.cues.map((c, i) => (i === index ? confirmCue(c) : c)),
            };
            latestProjectRef.current = patched;
            onProjectChange(patched);
            markDirty(true);
            await persistEdits();
          }
        } catch (cause) {
          setError((cause as Error).message);
        }
      })();
    }
  };

  // Keyboard shortcuts for cue navigation & single-cue playhead marking when not in tap mode or form inputs.
  useEffect(() => {
    if (tapMode) return;
    const onKey = (event: KeyboardEvent) => {
      if (event.defaultPrevented || event.ctrlKey || event.metaKey || event.isComposing) return;
      const target = event.target as Element | null;
      if (
        target?.closest?.(
          'input, textarea, select, [contenteditable], [role="slider"], [role="dialog"], [role="listbox"], [role="menu"]',
        )
      ) {
        return;
      }
      if (event.key === "ArrowDown" || event.key === "ArrowUp") {
        if (!visibleCueIndices.length) return;
        event.preventDefault();
        const delta = event.key === "ArrowDown" ? 1 : -1;
        const pos = visibleCueIndices.indexOf(selected);
        const nextIdx =
          pos >= 0
            ? visibleCueIndices[Math.max(0, Math.min(pos + delta, visibleCueIndices.length - 1))]
            : delta > 0
              ? visibleCueIndices.find((i) => i > selected) ?? visibleCueIndices[visibleCueIndices.length - 1]
              : [...visibleCueIndices].reverse().find((i) => i < selected) ?? visibleCueIndices[0];
        selectCue(nextIdx, !event.shiftKey);
      } else if (!event.altKey && !event.shiftKey && event.key === "[") {
        event.preventDefault();
        markSelectedCue("start");
      } else if (!event.altKey && !event.shiftKey && event.key === "]") {
        event.preventDefault();
        markSelectedCue("end");
      } else if (!event.altKey && !event.shiftKey && event.key.toLowerCase() === "m") {
        event.preventDefault();
        markSelectedCue("next");
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [tapMode, visibleCueIndices, selected, activeJob, project, time]);

  const timelineRows = useMemo(
    () => lyricTimelineRows(project, expandedTimelineRoles),
    [project, expandedTimelineRoles],
  );

  const lyricTime = time - settings.lyric_offset;
  const currentPlayingCues = activeCues(project.cues, lyricTime);
  const followCueIndex = useMemo(() => {
    if (!visibleCueIndices.length) return -1;
    if (filter !== "harmony") {
      const activeRegular = visibleCueIndices.find((i) => {
        const c = project.cues[i];
        return !isHarmonyCue(c) && c.start <= lyricTime && lyricTime < c.end;
      });
      if (activeRegular !== undefined) return activeRegular;
    }
    const activeAny = visibleCueIndices.find((i) => {
      const c = project.cues[i];
      return c.start <= lyricTime && lyricTime < c.end;
    });
    if (activeAny !== undefined) return activeAny;
    let lastPassed = -1;
    for (const i of visibleCueIndices) {
      if (project.cues[i].start <= lyricTime) lastPassed = i;
    }
    return lastPassed >= 0 ? lastPassed : visibleCueIndices[0];
  }, [visibleCueIndices, project.cues, lyricTime, filter]);

  // Keep right-hand cue list automatically following playback unless user recently scrolled or is typing inline.
  useEffect(() => {
    if (followCueIndex < 0 || tapMode || Date.now() < cueListFollowPausedUntil.current) return;
    const container = cueListRef.current;
    if (!container) return;
    const activeEl = document.activeElement;
    if (activeEl && container.contains(activeEl) && activeEl.matches("input, textarea, select")) return;
    scrollCueIntoView(followCueIndex, "follow");
  }, [followCueIndex, filter, tapMode]);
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
        }
      }}
    >
      {error && !(importOpen || alignDialogOpen || singerDialogOpen || styleDialogOpen || reflowText !== null) && (
        <Alert severity="error" sx={{ mb: 2 }} onClose={() => setError("")}>
          {error}
        </Alert>
      )}
      {message && (
        <Alert severity={messageSeverity} sx={{ mb: 2 }} onClose={() => setMessageState("")}>
          {message}
        </Alert>
      )}
      {pendingJob && (
        <Alert severity="info" icon={<CircularProgress size={18} />} sx={{ mb: 2 }}>
          正在后台处理：{pendingJob.stage || pendingJob.title}（可正常播放试听，完成后自动刷新歌词轴）
        </Alert>
      )}
      {(() => {
        const estimatedCount = project.cues.filter((c) => c.alignment?.estimated).length;
        const mismatch = project.cues.length >= 4 && estimatedCount / project.cues.length >= 0.35;
        if (!mismatch || tapMode) return null;
        return (
          <Alert
            severity="warning"
            sx={{ mb: 2 }}
            action={
              <Button color="inherit" size="small" sx={{ whiteSpace: "nowrap" }} onClick={() => setImportOpen(true)}>
                重新导入 / 搜索歌词
              </Button>
            }
          >
            当前有 {estimatedCount} / {project.cues.length} 句歌词未能与音频对齐（约{" "}
            {Math.round((estimatedCount / project.cues.length) * 100)}
            %）。通常是因为导入的参考歌词缺段、顺序不一致或与当前音频版本不匹配，建议更换完整歌词后重新对齐。
          </Alert>
        );
      })()}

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
          <Button data-playback-passthrough="" variant="outlined" size="small" startIcon={<FileUploadOutlined />} onClick={() => setImportOpen(true)}>
            导入 / 搜索歌词
          </Button>
          <Button
            data-playback-passthrough=""
            variant="outlined"
            size="small"
            startIcon={<AutoFixHighRounded />}
            disabled={!project.cues.length || Boolean(activeJob)}
            onClick={() => setAlignDialogOpen(true)}
          >
            AI 自动打轴
          </Button>
          <Button
            data-playback-passthrough=""
            variant={tapMode ? "contained" : "outlined"}
            size="small"
            startIcon={<KeyboardRounded />}
            disabled={!project.cues.length || Boolean(activeJob)}
            onClick={() => (tapMode ? setTapMode(false) : startTapMode())}
          >
            {tapMode ? "退出按键打轴" : "按键打轴"}
          </Button>
          <Button
            data-playback-passthrough=""
            variant="outlined"
            size="small"
            startIcon={<PeopleOutlineRounded />}
            disabled={!project.cues.length || Boolean(activeJob)}
            onClick={() => setSingerDialogOpen(true)}
          >
            角色与合唱
          </Button>
          <Button
            data-playback-passthrough=""
            variant="outlined"
            size="small"
            startIcon={<TuneRounded />}
            disabled={!project.cues.length || Boolean(activeJob)}
            onClick={() => setReflowText(project.cues.map(notation).join("\n"))}
          >
            重新分句
          </Button>
          <Button data-playback-passthrough="" variant="outlined" size="small" startIcon={<PaletteOutlined />} onClick={() => setStyleDialogOpen(true)}>
            字幕样式
          </Button>
        </Stack>

        <Stack direction="row" spacing={0.5} sx={{ alignItems: "center" }}>
          <Tooltip title="撤销 (Ctrl+Z)">
            <span>
              <IconButton data-playback-passthrough="" size="small" disabled={!undoStack.current.length || Boolean(activeJob)} onClick={() => handleUndoRedo(false)}>
                <UndoRounded fontSize="small" />
              </IconButton>
            </span>
          </Tooltip>
          <Tooltip title="重做 (Ctrl+Y)">
            <span>
              <IconButton data-playback-passthrough="" size="small" disabled={!redoStack.current.length || Boolean(activeJob)} onClick={() => handleUndoRedo(true)}>
                <RedoRounded fontSize="small" />
              </IconButton>
            </span>
          </Tooltip>
          {dirtyRef.current && (
            <Button
              data-playback-passthrough=""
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
      <div className="editor-grid" ref={editorGridRef}>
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
            mixRecipe={project.mix_settings}
            onTrackMixChange={(gains, singer_gains, singer_solo) => {
              const base = project.mix_settings || { ...DEFAULT_MIX_SETTINGS, key: project.key };
              commitProject(
                { ...project, mix_settings: { ...base, gains, singer_gains, singer_solo } },
                undefined,
                false,
              );
            }}
            onRateChange={(nextRate) => {
              if (!project.mix_settings) return;
              commitProject(
                { ...project, mix_settings: { ...project.mix_settings, tempo: Math.round(nextRate * 100) / 100 } },
                undefined,
                false,
              );
            }}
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
                  variant={!cueNeedsReview(cue) ? "text" : "outlined"}
                  disabled={Boolean(activeJob)}
                  onClick={() => handleConfirmCue(selected, true)}
                >
                  {!cueNeedsReview(cue)
                    ? "已校对（跳下一待校）"
                    : alignmentHighlight(cue)
                      ? "确认对齐并下一句"
                      : "标记已校对并下一句"}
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
                  data-playback-passthrough=""
                  size="small"
                  variant="outlined"
                  disabled={Boolean(activeJob)}
                  onClick={() => markSelectedCue("start")}
                >
                  设为当前播放点起唱 ({formatTime(time)})
                </Button>
                <Button
                  data-playback-passthrough=""
                  size="small"
                  variant="outlined"
                  disabled={Boolean(activeJob)}
                  onClick={() => markSelectedCue("end")}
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

        {/* Right Column: Scrollable Cue List, Inline Cue Timing & Batch Time Shift */}
        <div className="panel lyrics-panel">
          <Stack spacing={1.1} sx={{ mb: 1.25, flexShrink: 0 }}>
            <Stack direction="row" spacing={0.75} sx={{ alignItems: "center" }}>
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
                <MenuItem value="harmony">仅看：和声</MenuItem>
              </TextField>
              <Tooltip title="定位到当前播放时间的句子">
                <span>
                  <IconButton
                    data-playback-passthrough=""
                    size="small"
                    disabled={!project.cues.length}
                    aria-label="定位当前播放句"
                    onClick={() => {
                      cueListFollowPausedUntil.current = 0;
                      const activeIdx = project.cues.findIndex((c) => !isHarmonyCue(c) && c.start <= lyricTime && lyricTime < c.end);
                      const anyActiveIdx = activeIdx >= 0 ? activeIdx : project.cues.findIndex((c) => c.start <= lyricTime && lyricTime < c.end);
                      const nextIdx = project.cues.findIndex((c) => c.start >= lyricTime);
                      const fallbackIdx =
                        anyActiveIdx >= 0
                          ? anyActiveIdx
                          : nextIdx >= 0
                            ? nextIdx
                            : Math.max(0, project.cues.length - 1);
                      selectCue(fallbackIdx, false);
                      requestAnimationFrame(() => scrollCueIntoView(fallbackIdx, "follow"));
                    }}
                  >
                    <MyLocationRounded fontSize="small" />
                  </IconButton>
                </span>
              </Tooltip>
              <Tooltip title="在当前播放时间插入新句子">
                <span>
                  <Button
                    data-playback-passthrough=""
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
                            (item) => !isHarmonyCue(item) && rolesConflict(role, item.role) && item.start <= start && start < item.end,
                          )
                        ) {
                          throw new Error("当前播放点已有同角色歌词，请挪到空白处再添加");
                        }
                        const next = project.cues.find((item) => !isHarmonyCue(item) && rolesConflict(role, item.role) && item.start > start);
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
                  data-playback-passthrough=""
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
            <>
              <div
                className="cue-list"
                ref={cueListRef}
                onWheel={() => {
                  cueListFollowPausedUntil.current = Date.now() + 4500;
                }}
                onTouchMove={() => {
                  cueListFollowPausedUntil.current = Date.now() + 4500;
                }}
                onPointerDown={(event) => {
                  const target = event.target as HTMLElement | null;
                  if (event.target === event.currentTarget || target?.closest(".cue-inline-tools")) {
                    cueListFollowPausedUntil.current = Date.now() + 4500;
                  }
                }}
              >
                {project.cues.map((item, index) => {
                  const isHarmony = isHarmonyCue(item);
                  if (!matchesFilter(item, filter)) return null;
                  const isSelected = index === selected;
                  const warn = timingWarning(item);
                  const needsConfirm = cueNeedsReview(item);
                  const hasAlignmentWarn = Boolean(alignmentHighlight(item)) || ["时间待打点", "对齐待试听", "逐字待校"].includes(warn);
                  return (
                    <div
                      key={index}
                      data-cue-index={index}
                      className={`cue-row ${isSelected ? "selected" : ""} ${
                        currentPlayingCues.includes(item) ? "current" : ""
                      } ${isHarmony ? "harmony-cue" : ""} ${alignmentHighlight(item) ? `alignment-${alignmentHighlight(item)}` : ""}`}
                      style={{ "--cue-color": singerTimelineColor(item, project) } as CSSProperties}
                    >
                      <div className="cue-row-main">
                        <button
                          type="button"
                          data-playback-passthrough=""
                          className="cue-content"
                          onClick={() => selectCue(index)}
                        >
                          <span className="cue-time">
                            {String(index + 1).padStart(2, "0")} · {formatCueRange(item.start, item.end)}
                            {isHarmony ? " · 居中层" : ""}
                            {!needsConfirm ? " · 已校" : ""}
                          </span>
                          <span>
                            {isHarmony || (item.role && item.role !== "lead") ? `${singerLabel(item, project)} · ` : ""}
                            {cueText(item)}
                          </span>
                          {warn && <span className="cue-word-mark">{warn}</span>}
                        </button>
                        <IconButton
                          data-playback-passthrough=""
                          size="small"
                          aria-label={`删除第 ${index + 1} 句`}
                          disabled={Boolean(activeJob)}
                          onClick={() => {
                            const nextCues = project.cues.filter((_, i) => i !== index);
                            commitProject(
                              { ...project, cues: nextCues },
                              Math.min(selected, Math.max(0, nextCues.length - 1)),
                            );
                          }}
                        >
                          <DeleteOutlineRounded fontSize="small" />
                        </IconButton>
                      </div>

                      {isSelected && (
                        <div className="cue-inline-tools">
                          <div className="cue-inline-actions">
                            <button
                              type="button"
                              data-playback-passthrough=""
                              className="cue-tool-btn primary"
                              disabled={Boolean(activeJob)}
                              title="将当前播放点设为本句起唱（快捷键 [）"
                              onClick={() => markSelectedCue("start")}
                            >
                              [ 设为起唱
                            </button>
                            <button
                              type="button"
                              data-playback-passthrough=""
                              className="cue-tool-btn primary"
                              disabled={Boolean(activeJob)}
                              title="将当前播放点设为本句结束（快捷键 ]）"
                              onClick={() => markSelectedCue("end")}
                            >
                              ] 设为结束
                            </button>
                            <button
                              type="button"
                              data-playback-passthrough=""
                              className="cue-tool-btn accent"
                              disabled={Boolean(activeJob)}
                              title="将当前播放点设为本句起唱并跳到下一句（快捷键 M）"
                              onClick={() => markSelectedCue("next")}
                            >
                              打点下一句
                            </button>
                            <button
                              type="button"
                              data-playback-passthrough=""
                              className="cue-tool-btn"
                              disabled={Boolean(activeJob)}
                              title="本句整体提前 0.1 秒"
                              onClick={() => applySingleCueTiming(index, { shift: -0.1 })}
                            >
                              -0.1s
                            </button>
                            <button
                              type="button"
                              data-playback-passthrough=""
                              className="cue-tool-btn"
                              disabled={Boolean(activeJob)}
                              title="本句整体延后 0.1 秒"
                              onClick={() => applySingleCueTiming(index, { shift: 0.1 })}
                            >
                              +0.1s
                            </button>
                          </div>

                          <div className="cue-inline-inputs">
                            <label className="cue-time-field">
                              <span>起</span>
                              <input
                                type="number"
                                step="0.05"
                                min="0"
                                aria-label="选中句起唱秒数"
                                value={startDraft}
                                disabled={Boolean(activeJob)}
                                onChange={(e) => {
                                  const raw = e.target.value;
                                  setStartDraft(raw);
                                  const val = Number(raw);
                                  if (raw !== "" && Number.isFinite(val) && Math.abs(val - item.start) <= 0.5) {
                                    applySingleCueTiming(index, { start: val });
                                  }
                                }}
                                onBlur={() => {
                                  const val = Number(startDraft);
                                  if (startDraft !== "" && Number.isFinite(val) && val !== item.start) {
                                    applySingleCueTiming(index, { start: val });
                                  } else {
                                    setStartDraft(String(Math.round(item.start * 100) / 100));
                                  }
                                }}
                                onKeyDown={(e) => {
                                  if (e.key === "Enter") {
                                    e.preventDefault();
                                    e.currentTarget.blur();
                                  } else if (e.key === "Escape") {
                                    e.preventDefault();
                                    setStartDraft(String(Math.round(item.start * 100) / 100));
                                    e.currentTarget.blur();
                                  }
                                }}
                              />
                              <small>s</small>
                            </label>

                            <label className="cue-time-field">
                              <span>止</span>
                              <input
                                type="number"
                                step="0.05"
                                min="0"
                                aria-label="选中句结束秒数"
                                value={endDraft}
                                disabled={Boolean(activeJob)}
                                onChange={(e) => {
                                  const raw = e.target.value;
                                  setEndDraft(raw);
                                  const val = Number(raw);
                                  if (raw !== "" && Number.isFinite(val) && Math.abs(val - item.end) <= 0.5) {
                                    applySingleCueTiming(index, { end: val });
                                  }
                                }}
                                onBlur={() => {
                                  const val = Number(endDraft);
                                  if (endDraft !== "" && Number.isFinite(val) && val !== item.end) {
                                    applySingleCueTiming(index, { end: val });
                                  } else {
                                    setEndDraft(String(Math.round(item.end * 100) / 100));
                                  }
                                }}
                                onKeyDown={(e) => {
                                  if (e.key === "Enter") {
                                    e.preventDefault();
                                    e.currentTarget.blur();
                                  } else if (e.key === "Escape") {
                                    e.preventDefault();
                                    setEndDraft(String(Math.round(item.end * 100) / 100));
                                    e.currentTarget.blur();
                                  }
                                }}
                              />
                              <small>s</small>
                            </label>

                            <button
                              type="button"
                              data-playback-passthrough=""
                              className={`cue-tool-btn review-btn${hasAlignmentWarn ? " accent" : ""}`}
                              disabled={Boolean(activeJob)}
                              title={needsConfirm ? "确认本句时间轴已对齐，并跳到下一待校句" : "跳到下一句待校对歌词"}
                              onClick={() => handleConfirmCue(index, false)}
                            >
                              ✓ {!needsConfirm ? "下一待校" : hasAlignmentWarn ? "确认对齐" : "确认校对"}
                            </button>
                          </div>
                        </div>
                      )}
                    </div>
                  );
                })}
              </div>

              <div className="cue-shortcuts-hint">
                空格 播放/暂停 · ←/→ 快退进 (Shift ±1s) · ↑/↓ 切句 · [ 起唱 · ] 结束 · M 打点下一句
              </div>
            </>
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
                const swatch = row.id === "harmony"
                  ? HARMONY_TIMELINE_COLOR
                  : row.child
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
                          data-playback-passthrough=""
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

      <LyricsDialogs
        key={asset.id}
        asset={asset}
        project={project}
        settings={settings}
        capabilities={capabilities}
        selected={selected}
        cue={cue}
        style={style}
        activeJob={pendingJob}
        busy={busy}
        error={error}
        importOpen={importOpen}
        alignDialogOpen={alignDialogOpen}
        singerDialogOpen={singerDialogOpen}
        styleDialogOpen={styleDialogOpen}
        reflowText={reflowText}
        isDirty={() => dirtyRef.current}
        setBusy={setBusy}
        setError={setError}
        setMessage={(text) => setMessage(text)}
        setImportOpen={setImportOpen}
        setAlignDialogOpen={setAlignDialogOpen}
        setSingerDialogOpen={setSingerDialogOpen}
        setStyleDialogOpen={setStyleDialogOpen}
        setReflowText={setReflowText}
        persistEdits={persistEdits}
        commitProject={commitProject}
        onReplaceServerProject={(saved) => {
          latestProjectRef.current = saved;
          onProjectChange(saved);
          markDirty(false);
          setSelected(0);
        }}
        onJob={handleJob}
        onOpenSettings={onOpenSettings}
        preflight={preflight}
      />
    </section>
  );
}
// #endregion

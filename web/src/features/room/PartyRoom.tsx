import { useEffect, useMemo, useRef, useState, type DragEvent } from "react";
import {
  Alert,
  Button,
  Checkbox,
  Chip,
  Dialog,
  DialogActions,
  DialogContent,
  DialogTitle,
  FormControlLabel,
  IconButton,
  Menu,
  MenuItem,
  Slider,
  Stack,
  Tab,
  Tabs,
  TextField,
  Tooltip,
  Typography,
} from "@mui/material";
import {
  ArrowDownwardRounded,
  ArrowUpwardRounded,
  CastConnectedRounded,
  CheckRounded,
  ClearAllRounded,
  DeleteOutlineRounded,
  DragIndicatorRounded,
  LibraryMusicRounded,
  MicRounded,
  MoreHorizRounded,
  PlayArrowRounded,
  PlaylistAddRounded,
  ReplayRounded,
  SkipNextRounded,
  SkipPreviousRounded,
  TuneRounded,
  VerticalAlignTopRounded,
} from "@mui/icons-material";
import { ApiError, api, post } from "../../api";
import { libraryProjects } from "../../jobs";
import {
  moveQueuedEntry,
  newRequestId,
  nextEntry,
  pinEntry,
  previousEntry,
  reorderEntry,
  singingStatus,
  type SingingEntry,
  type SingingQueue,
} from "../../party";
import Player from "../../Player";
import { trackPresets } from "../../trackAudio";
import { hasAvailableSource, type Asset, type PlaybackClock, type Project, type Settings, type StudioCapabilities } from "../../types";
import { isPlayable, matchesSong } from "../library/songSearch";
import type { CastLibrary } from "./CastPicker";
import RoomConnections from "./RoomConnections";
import "./room.css";

interface Props extends Pick<CastLibrary, "jobs" | "onJob" | "preflight"> {
  assets: Asset[];
  queue?: SingingQueue;
  settings: Settings;
  capabilities: StudioCapabilities;
  suspended?: boolean;
  keyboardEnabled?: boolean;
  autoPlayEntry?: string;
  onQueue: (queue: SingingQueue) => void;
  onAdd: (asset: Asset) => Promise<SingingQueue | undefined>;
  onOpenStudio: (asset: Asset) => void;
  goLibrary: () => void;
  setCurrentId: (id: string) => void;
  onRefresh?: () => Promise<void>;
}

// Resolve the active playable asset, synthesizing a fallback record if library state lags behind queue state.
export function resolvePlayableAsset(current: SingingEntry | undefined, assets: Asset[]): Asset | undefined {
  if (!current) return undefined;
  const source = assets.find((a) => a.id === current.asset_id);
  if (current.prepared_asset_id) {
    return (
      assets.find((a) => a.id === current.prepared_asset_id) || {
        id: current.prepared_asset_id,
        title: source?.title || "正在准备曲目…",
        kind: "video",
        created_at: 0,
      }
    );
  }
  return (
    source || {
      id: current.asset_id,
      title: "正在准备曲目…",
      kind: "project",
      created_at: 0,
    }
  );
}

export default function PartyRoom({
  assets,
  jobs,
  onJob,
  preflight,
  queue,
  settings,
  capabilities,
  suspended,
  keyboardEnabled,
  autoPlayEntry,
  onQueue,
  onAdd,
  onOpenStudio,
  goLibrary,
  setCurrentId,
  onRefresh,
}: Props) {
  const [loadedProject, setLoadedProject] = useState<{ assetId: string; editedAt?: number; value: Project } | null>(
    null,
  );
  const [projectError, setProjectError] = useState("");
  const [projectRetrySeq, setProjectRetrySeq] = useState(0);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [editing, setEditing] = useState<SingingEntry>();
  const [stems, setStems] = useState<{ id: string; label: string; available: boolean }[]>([]);
  const [stemLoading, setStemLoading] = useState(false);
  const [dialog, setDialog] = useState<"connections" | "picker" | "clear">();
  const [query, setQuery] = useState("");
  const [autoPlayId, setAutoPlayId] = useState("");
  const [queueTab, setQueueTab] = useState<"queue" | "history">("queue");
  const [actions, setActions] = useState<{ id: string; anchor: HTMLElement }>();
  const [draggingId, setDraggingId] = useState<string | null>(null);
  const [dropTarget, setDropTarget] = useState<{ id: string; position: "before" | "after" } | null>(null);

  const pendingCommand = useRef<{ key: string; requestId: string } | null>(null);
  const inFlight = useRef(false);
  const clock = useRef<PlaybackClock>({ time: 0, playing: false, rate: 1 });

  const entries = queue?.entries || [];
  const current = entries.find((e) => e.status === "current" || e.status === "preparing");
  const prevSong = useMemo(() => previousEntry(entries), [entries]);
  const nextSong = useMemo(() => nextEntry(entries), [entries]);
  const pendingEntries = useMemo(() => entries.filter((e) => e.status === "pending"), [entries]);
  const queuedEntries = useMemo(() => entries.filter((e) => e.status === "queued"), [entries]);
  const actionIndex = actions ? queuedEntries.findIndex(entry => entry.id === actions.id) : -1;
  const historyEntries = useMemo(
    () => entries.filter((e) => ["completed", "skipped", "rejected"].includes(e.status)).reverse(),
    [entries],
  );

  const assetTitle = (assetId?: string) => assets.find((a) => a.id === assetId)?.title || "歌曲已被移除";
  const source = assets.find((a) => a.id === current?.asset_id);
  const playable = resolvePlayableAsset(current, assets);
  const project = loadedProject && loadedProject.assetId === current?.asset_id ? loadedProject.value : null;
  const singableSongs = useMemo(() => libraryProjects(assets).filter(isPlayable), [assets]);
  const matchingSongs = useMemo(() => singableSongs.filter(song => matchesSong(song, query)), [singableSongs, query]);
  const editingAsset = assets.find(item => item.id === editing?.asset_id);
  const canMix = editingAsset?.kind === "project";

  // #region Queue commands
  const command = async (operation: string, values: Record<string, unknown> = {}, silent422 = false) => {
    if (!queue || inFlight.current) return;
    inFlight.current = true;
    setBusy(true);
    setError("");
    const key = JSON.stringify({ operation, ...values });
    if (pendingCommand.current?.key !== key) {
      pendingCommand.current = { key, requestId: newRequestId() };
    }
    try {
      const next = await post<SingingQueue>("/party/queue", {
        operation,
        revision: queue.revision,
        request_id: pendingCommand.current.requestId,
        ...values,
      });
      pendingCommand.current = null;
      onQueue(next);
      return next;
    } catch (cause) {
      pendingCommand.current = null;
      if (silent422 && cause instanceof ApiError && cause.status === 422) {
        return null;
      }
      if (cause instanceof ApiError && cause.status === 422 && ["previous", "switch", "clear_history"].includes(operation)) {
        setError("后端服务尚未重启以加载新接口，请重启 start.cmd 后重试该功能。");
      } else {
        setError((cause as Error).message);
      }
      try {
        onQueue(await api<SingingQueue>("/party/queue"));
      } catch {
        // Ignore secondary queue refresh failure.
      }
    } finally {
      inFlight.current = false;
      setBusy(false);
    }
  };

  const scrollToStage = () => {
    if (typeof window !== "undefined" && window.scrollY > 120) {
      window.scrollTo({ top: 0, behavior: "smooth" });
    }
  };

  const finishCurrent = async (operation: "finish" | "skip", advance = false) => {
    if (!current) return;
    if (advance && nextSong) {
      setAutoPlayId(nextSong.id);
    }
    await command(operation, { entry_id: current.id, advance });
  };

  const goPrevious = async () => {
    if (!prevSong) return;
    setAutoPlayId(prevSong.id);
    const saved = await command("previous");
    if (saved) scrollToStage();
  };

  const startEntry = async (entryId: string) => {
    setAutoPlayId(entryId);
    const saved = await command("start", { entry_id: entryId });
    if (saved) scrollToStage();
  };

  const switchTo = async (entryId: string) => {
    if (!queue) return;
    const target = queue.entries.find((e) => e.id === entryId);
    setAutoPlayId(entryId);
    const saved = await command("switch", { entry_id: entryId }, target?.status === "queued");
    if (saved) {
      scrollToStage();
      return;
    }
    // NOTE: Fallback for an un-restarted backend that predates the atomic "switch" operation.
    if (saved === null && target?.status === "queued" && !inFlight.current) {
      inFlight.current = true;
      setBusy(true);
      setError("");
      try {
        let latest = await api<SingingQueue>("/party/queue");
        const active = latest.entries.find((e) => e.status === "current" || e.status === "preparing");
        if (active) {
          latest = await post<SingingQueue>("/party/queue", {
            operation: "skip",
            revision: latest.revision,
            request_id: newRequestId(),
            entry_id: active.id,
            advance: false,
          });
        }
        latest = await post<SingingQueue>("/party/queue", {
          operation: "start",
          revision: latest.revision,
          request_id: newRequestId(),
          entry_id: entryId,
        });
        onQueue(latest);
        scrollToStage();
      } catch (cause) {
        setError((cause as Error).message);
      } finally {
        inFlight.current = false;
        setBusy(false);
      }
    }
  };

  const clearHistory = async () => {
    if (!queue || !historyEntries.length) return;
    const saved = await command("clear_history", {}, true);
    if (saved !== null) return;
    // NOTE: Fallback for an un-restarted backend that predates "clear_history".
    if (!inFlight.current) {
      inFlight.current = true;
      setBusy(true);
      setError("");
      try {
        let latest = await api<SingingQueue>("/party/queue");
        const removable = latest.entries.filter((e) => ["completed", "skipped", "rejected"].includes(e.status));
        for (const item of removable) {
          latest = await post<SingingQueue>("/party/queue", {
            operation: "remove",
            revision: latest.revision,
            request_id: newRequestId(),
            entry_id: item.id,
          });
        }
        onQueue(latest);
      } catch (cause) {
        setError((cause as Error).message);
      } finally {
        inFlight.current = false;
        setBusy(false);
      }
    }
  };

  const quickPickAndStart = async (song: Asset) => {
    setBusy(true);
    setError("");
    try {
      const saved = await onAdd(song);
      if (!saved) return;
      setDialog(undefined);
      setQueueTab("queue");
      if (!saved.entries.some((entry) => ["current", "preparing"].includes(entry.status))) {
        const entry = saved.entries.at(-1);
        if (entry) {
          setAutoPlayId(entry.id);
          onQueue(
            await post<SingingQueue>("/party/queue", {
              operation: "start",
              revision: saved.revision,
              request_id: newRequestId(),
              entry_id: entry.id,
            }),
          );
        }
      }
    } catch (cause) {
      setError((cause as Error).message);
    } finally {
      setBusy(false);
    }
  };
  // #endregion

  // #region Drag and drop reordering
  const handleDragStart = (event: DragEvent<HTMLDivElement>, id: string) => {
    if (busy || (event.target as HTMLElement | null)?.closest?.("button, a, input, [role='button']")) {
      event.preventDefault();
      return;
    }
    setDraggingId(id);
    event.dataTransfer.effectAllowed = "move";
    event.dataTransfer.setData("text/plain", id);
  };

  const handleDragOver = (event: DragEvent<HTMLDivElement>, targetId: string) => {
    if (!draggingId || draggingId === targetId) return;
    event.preventDefault();
    event.dataTransfer.dropEffect = "move";
    const rect = event.currentTarget.getBoundingClientRect();
    const position: "before" | "after" = event.clientY < rect.top + rect.height / 2 ? "before" : "after";
    setDropTarget((prev) => (prev?.id === targetId && prev.position === position ? prev : { id: targetId, position }));
  };

  const handleDrop = (event: DragEvent<HTMLDivElement>, targetId: string) => {
    event.preventDefault();
    const sourceId = draggingId || event.dataTransfer.getData("text/plain");
    const position = dropTarget?.id === targetId ? dropTarget.position : "before";
    setDraggingId(null);
    setDropTarget(null);
    if (!sourceId || sourceId === targetId || !queue) return;
    const order = reorderEntry(queue.entries, sourceId, targetId, position);
    if (order.some((id, idx) => id !== queue.entries[idx]?.id)) {
      void command("reorder", { order });
    }
  };

  const handleDragEnd = () => {
    setDraggingId(null);
    setDropTarget(null);
  };
  // #endregion

  // #region Effects
  useEffect(() => {
    setCurrentId(current?.asset_id || "");
  }, [current?.asset_id]);

  useEffect(() => {
    if (!current || !onRefresh) return;
    const missingSource = !assets.some((a) => a.id === current.asset_id);
    const missingPrepared = Boolean(
      current.prepared_asset_id && !assets.some((a) => a.id === current.prepared_asset_id),
    );
    if (missingSource || missingPrepared) {
      void onRefresh();
    }
  }, [current?.asset_id, current?.prepared_asset_id, assets, onRefresh]);

  useEffect(() => {
    setProjectError("");
  }, [current?.id, current?.asset_id]);

  useEffect(() => {
    if (!current || suspended || (source && source.kind !== "project")) return;
    if (loadedProject?.assetId === current.asset_id && loadedProject.editedAt === source?.edited_at) return;
    let active = true;
    const targetId = current.asset_id;
    const editedAt = source?.edited_at;
    setProjectError("");
    void api<Project>(`/assets/${targetId}/project`)
      .then((p) => {
        if (!active) return;
        setLoadedProject({ assetId: targetId, editedAt, value: p });
        setProjectError("");
      })
      .catch((cause) => {
        if (active) setProjectError((cause as Error).message);
      });
    return () => {
      active = false;
    };
  }, [
    current?.id,
    current?.asset_id,
    current?.status,
    source?.id,
    source?.kind,
    source?.edited_at,
    suspended,
    projectRetrySeq,
    loadedProject?.assetId,
    loadedProject?.editedAt,
  ]);

  useEffect(() => {
    let active = true;
    setStems([]);
    if (editingAsset?.kind !== "project") {
      setStemLoading(false);
      return;
    }
    setStemLoading(true);
    void api<{ stems: typeof stems }>(`/assets/${editingAsset.id}/production`)
      .then((value) => {
        if (active) setStems(value.stems);
      })
      .catch((cause) => {
        if (active) setError((cause as Error).message);
      })
      .finally(() => {
        if (active) setStemLoading(false);
      });
    return () => {
      active = false;
    };
  }, [editingAsset?.id, editingAsset?.kind, editingAsset?.edited_at]);

  useEffect(() => {
    if (suspended) {
      setAutoPlayId("");
      setDialog(undefined);
      setEditing(undefined);
      setActions(undefined);
    }
  }, [suspended]);

  useEffect(() => {
    clock.current = { time: 0, playing: false, rate: current?.rate || 1 };
  }, [current?.id]);

  useEffect(() => {
    if (current?.status !== "current" || suspended) return;
    let sending = false;
    let active = true;
    const timer = setInterval(() => {
      if (sending) return;
      sending = true;
      void post("/party/clock", { entry_id: current.id, ...clock.current })
        .catch((cause) => {
          if (active) setError((cause as Error).message);
        })
        .finally(() => {
          sending = false;
        });
    }, 3000);
    return () => {
      active = false;
      clearInterval(timer);
    };
  }, [current?.id, current?.status, suspended]);

  // #endregion

  const problem = error && <Alert severity="error" onClose={() => setError("")}>{error}</Alert>;

  return (
    <div className="stage-page page-enter">
      <div className="section-heading">
        <Typography variant="h4">欢唱房</Typography>
        <Stack direction="row" sx={{ flexWrap: "wrap", gap: 1 }}>
          <Tooltip describeChild title="大屏投屏、第二屏与扫码点歌">
            <Button variant="outlined" startIcon={<CastConnectedRounded />} aria-haspopup="dialog"
              onClick={() => setDialog("connections")}>
              设备与邀请
            </Button>
          </Tooltip>
          {singableSongs.length > 0 && (
            <Button variant="contained" startIcon={<PlaylistAddRounded />} aria-haspopup="dialog"
              onClick={() => { setQuery(""); setDialog("picker"); }}>
              点歌
            </Button>
          )}
        </Stack>
      </div>

      {!editing && dialog !== "picker" && problem}

      <div className="stage-grid">
        <Stack className="room-stage" spacing={1.5}>
          {current ? (
            <div className="room-now">
              <div className="room-track">
                <Chip size="small" color="secondary" icon={<MicRounded />}
                  label={current.status === "preparing" ? "正在准备" : "正在演唱"} />
                <Typography variant="h6" noWrap title={source?.title}>{source?.title || "正在准备曲目…"}</Typography>
              </div>
              <Stack direction="row" sx={{ alignItems: "center", flexWrap: "wrap", gap: 1 }}>
                <Typography variant="body2" color="text.secondary" sx={{ mr: "auto", overflowWrap: "anywhere" }}>
                  {current.singer && `${current.singer} · `}
                  {current.key === 0 ? "原调" : `${current.key > 0 ? "+" : ""}${current.key} 半音`}
                </Typography>
                <Button size="small" startIcon={<TuneRounded />} disabled={busy}
                  onClick={() => setEditing({ ...current, gains: { ...current.gains } })}>
                  调音
                </Button>
                {source && source.kind !== "bundle" && (
                  <Button size="small" onClick={() => onOpenStudio(source)}>编辑歌曲</Button>
                )}
              </Stack>
              <div className="room-transport">
                <Tooltip title={prevSong ? `上一首：${assetTitle(prevSong.asset_id)}` : "暂无上一首"}>
                  <span>
                    <Button size="small" variant="outlined" startIcon={<SkipPreviousRounded />}
                      disabled={busy || !prevSong} onClick={() => void goPrevious()}>
                      上一首
                    </Button>
                  </span>
                </Tooltip>
                <Tooltip describeChild title={nextSong ? `跳过本首，播放：${assetTitle(nextSong.asset_id)}` : "跳过当前歌曲"}>
                  <Button size="small" variant="outlined" startIcon={<SkipNextRounded />}
                    disabled={busy} onClick={() => void finishCurrent("skip", true)}>
                    跳过
                  </Button>
                </Tooltip>
                <Button size="small" variant="contained" disabled={busy} onClick={() => void finishCurrent("finish", true)}>
                  {nextSong ? "唱完切下首" : "唱完"}
                </Button>
              </div>
            </div>
          ) : (
            <div className="panel empty-state room-idle">
              <MicRounded sx={{ fontSize: 40, color: "secondary.main" }} />
              {!queue ? (
                <Typography color="text.secondary">正在同步点歌队列…</Typography>
              ) : nextSong ? (
                <>
                  <Typography variant="body2" color="text.secondary">
                    下一首{nextSong.singer ? ` · ${nextSong.singer}` : ""}
                  </Typography>
                  <Typography variant="h5">{assetTitle(nextSong.asset_id)}</Typography>
                  <Button variant="contained" startIcon={<PlayArrowRounded />} disabled={busy}
                    onClick={() => void startEntry(nextSong.id)}>
                    开始演唱
                  </Button>
                </>
              ) : singableSongs.length ? (
                <>
                  <Typography variant="h5">选一首歌开唱</Typography>
                  <Stack direction="row" sx={{ gap: 1, flexWrap: "wrap", justifyContent: "center" }}>
                    {singableSongs.slice(0, 4).map(song => (
                      <Button key={song.id} variant="outlined" startIcon={<PlayArrowRounded />}
                        disabled={busy} onClick={() => void quickPickAndStart(song)}>
                        {song.title}
                      </Button>
                    ))}
                  </Stack>
                </>
              ) : (
                <>
                  <Typography variant="h5">曲库里还没有可唱的歌</Typography>
                  <Typography color="text.secondary">
                    {hasAvailableSource(capabilities) ? "粘贴视频链接或上传本地音视频，制作第一首歌。" : "上传本地音视频，制作第一首歌。"}
                  </Typography>
                  <Button variant="contained" startIcon={<LibraryMusicRounded />} onClick={goLibrary}>
                    去曲库添加歌曲
                  </Button>
                </>
              )}
              {prevSong && (
                <Button startIcon={<SkipPreviousRounded />} disabled={busy} onClick={() => void goPrevious()}>
                  返回上一首：{assetTitle(prevSong.asset_id)}
                </Button>
              )}
            </div>
          )}

          {current?.status === "preparing" && (
            <Alert severity="info">正在为本次演唱实时合成升降调与伴唱音轨，请稍候几秒…</Alert>
          )}

          {projectError && current?.status === "current" && (!source || source.kind === "project") && !project && (
            <Alert
              severity="warning"
              action={
                <Button color="inherit" size="small" onClick={() => setProjectRetrySeq((n) => n + 1)}>
                  重试
                </Button>
              }
            >
              歌词与分轨信息加载失败（{projectError}），当前先以基础视频模式播放。
            </Alert>
          )}

          {current?.status === "current" && playable && (
            <Player
              key={current.id}
              asset={playable}
              project={project}
              settings={settings}
              initialTime={0}
              initialRate={current.rate}
              autoPlay={!suspended && (autoPlayId === current.id || autoPlayEntry === current.id)}
              suspended={suspended}
              collapseMixer
              keyboardEnabled={keyboardEnabled !== false && !dialog && !editing && actionIndex < 0}
              onClock={(value) => {
                clock.current = value;
              }}
              onEnded={() => void finishCurrent("finish", settings.auto_play_next)}
            />
          )}
        </Stack>

        <section className="panel queue-panel" aria-label="点歌队列">
          <Tabs
            value={queueTab}
            onChange={(_, value: "queue" | "history") => setQueueTab(value)}
            variant="fullWidth"
            className="queue-tabs"
            aria-label="点歌队列"
          >
            <Tab value="queue" label={`待唱 ${queuedEntries.length}${pendingEntries.length ? ` · 待审核 ${pendingEntries.length}` : ""}`} />
            <Tab value="history" label={`历史 ${historyEntries.length}`} />
          </Tabs>

          {!queue ? null : queueTab === "queue" ? (
            <Stack spacing={1} sx={{ mt: 1.5 }}>
              {pendingEntries.length > 0 && (
                <div className="queue-section">
                  <Typography variant="caption" className="queue-section-label">
                    来宾点歌待审核（{pendingEntries.length}）
                  </Typography>
                  {pendingEntries.map((entry) => (
                    <div className="queue-row queue-row-pending" key={entry.id}>
                      <div className="queue-song">
                        <span>{assetTitle(entry.asset_id)}</span>
                        <small>
                          {entry.singer ? `${entry.singer} · ` : ""}
                          {singingStatus[entry.status]}
                          {entry.key !== 0 ? ` · ${entry.key > 0 ? "+" : ""}${entry.key} 半音` : ""}
                          {entry.rate !== 1 ? ` · ${entry.rate}×` : ""}
                        </small>
                      </div>
                      <Stack direction="row" spacing={0.5} sx={{ alignItems: "center" }}>
                        <Button
                          size="small"
                          variant="contained"
                          startIcon={<CheckRounded />}
                          disabled={busy || !entry.available}
                          onClick={() => void command("approve", { entry_id: entry.id })}
                        >
                          接收
                        </Button>
                        <Button size="small" color="error" disabled={busy} onClick={() => void command("reject", { entry_id: entry.id })}>
                          婉拒
                        </Button>
                      </Stack>
                    </div>
                  ))}
                </div>
              )}

              {queuedEntries.length === 0 ? (
                !pendingEntries.length && (
                  <Typography variant="body2" color="text.secondary" sx={{ py: 3, textAlign: "center" }}>
                    {current ? "暂无下一首，点歌后会排在这里。" : "还没有待唱歌曲。"}
                  </Typography>
                )
              ) : (
                <div className="queue-list">
                  {queuedEntries.map((entry, qIndex) => {
                    const isDragging = draggingId === entry.id;
                    const dropClass =
                      dropTarget?.id === entry.id
                        ? dropTarget.position === "before"
                          ? "queue-row-drop-before"
                          : "queue-row-drop-after"
                        : "";
                    return (
                      <div
                        key={entry.id}
                        draggable={!busy}
                        onDragStart={(e) => handleDragStart(e, entry.id)}
                        onDragOver={(e) => handleDragOver(e, entry.id)}
                        onDrop={(e) => handleDrop(e, entry.id)}
                        onDragEnd={handleDragEnd}
                        className={`queue-row queue-row-queued ${isDragging ? "queue-row-dragging" : ""} ${dropClass}`}
                      >
                        <div className="queue-drag-handle" aria-label="拖动排序" title="按住拖动切换位置">
                          <DragIndicatorRounded fontSize="small" />
                        </div>

                        <div className="queue-song">
                          <span title={assetTitle(entry.asset_id)}>
                            {nextSong?.id === entry.id ? "下一首 · " : `${qIndex + 1}. `}
                            {assetTitle(entry.asset_id)}
                          </span>
                          <small>
                            {entry.singer ? `${entry.singer} · ` : ""}
                            {entry.key === 0 ? "原调" : `${entry.key > 0 ? "+" : ""}${entry.key} 半音`}
                            {entry.rate !== 1 ? ` · ${entry.rate}×` : ""}
                          </small>
                          {!entry.available && (
                            <Typography variant="caption" color="error">
                              原媒体已不可用
                            </Typography>
                          )}
                          {entry.preparation_failed && (
                            <Typography variant="caption" color="error">
                              变调准备失败，请点调音重试
                            </Typography>
                          )}
                        </div>

                        <Stack
                          direction="row"
                          spacing={0.25}
                          className="queue-row-actions"
                          draggable={false}
                          onMouseDown={(e) => e.stopPropagation()}
                          onDragStart={(e) => {
                            e.preventDefault();
                            e.stopPropagation();
                          }}
                        >
                          <Tooltip title={current ? "立即切到这首" : "立即开唱"}>
                            <span>
                              <IconButton
                                size="small"
                                disabled={busy || !entry.available}
                                aria-label={current ? "立即切到这首" : "立即开唱"}
                                onClick={() => void (current ? switchTo(entry.id) : startEntry(entry.id))}
                              >
                                <PlayArrowRounded fontSize="small" />
                              </IconButton>
                            </span>
                          </Tooltip>
                          <Tooltip title="升降调 / 调音">
                            <span>
                              <IconButton
                                size="small"
                                disabled={busy}
                                aria-label="调音"
                                onClick={() => setEditing({ ...entry, gains: { ...entry.gains } })}
                              >
                                <TuneRounded fontSize="small" />
                              </IconButton>
                            </span>
                          </Tooltip>
                          <Tooltip describeChild title="排序或移除">
                            <IconButton size="small" aria-label={`更多操作：${assetTitle(entry.asset_id)}`}
                              aria-haspopup="menu" aria-expanded={actions?.id === entry.id} disabled={busy}
                              onClick={event => setActions({ id: entry.id, anchor: event.currentTarget })}>
                              <MoreHorizRounded fontSize="small" />
                            </IconButton>
                          </Tooltip>
                        </Stack>
                      </div>
                    );
                  })}
                </div>
              )}
            </Stack>
          ) : (
            <Stack spacing={1} sx={{ mt: 1.5 }}>
              {historyEntries.length > 0 && (
                <Stack direction="row" sx={{ justifyContent: "space-between", alignItems: "center", px: 0.5 }}>
                  <Typography variant="caption" color="text.secondary">演唱、跳过与婉拒记录</Typography>
                  <Button
                    size="small"
                    color="inherit"
                    startIcon={<ClearAllRounded />}
                    disabled={busy}
                    onClick={() => setDialog("clear")}
                  >
                    清空历史
                  </Button>
                </Stack>
              )}

              {historyEntries.length === 0 ? (
                <Typography variant="body2" color="text.secondary" sx={{ py: 3, textAlign: "center" }}>
                  还没有历史记录。
                </Typography>
              ) : (
                historyEntries.map((entry) => {
                  const songAsset = assets.find((a) => a.id === entry.asset_id);
                  return (
                    <div className="queue-row queue-row-history" key={entry.id}>
                      <div className="queue-song">
                        <span>{assetTitle(entry.asset_id)}</span>
                        <small>
                          {entry.singer ? `${entry.singer} · ` : ""}
                          {singingStatus[entry.status]}
                          {entry.key !== 0 ? ` · ${entry.key > 0 ? "+" : ""}${entry.key} 半音` : ""}
                          {entry.rate !== 1 ? ` · ${entry.rate}×` : ""}
                        </small>
                      </div>
                      <Stack direction="row" spacing={0.25} className="queue-row-actions">
                        <Tooltip title="立即重唱">
                          <span>
                            <IconButton
                              size="small"
                              disabled={busy || !entry.available}
                              aria-label="立即重唱"
                              onClick={() => void switchTo(entry.id)}
                            >
                              <ReplayRounded fontSize="small" />
                            </IconButton>
                          </span>
                        </Tooltip>
                        {songAsset && (
                          <Tooltip title="再次加入待唱队列">
                            <span>
                              <IconButton
                                size="small"
                                disabled={busy || !entry.available}
                                aria-label="再点一首"
                                onClick={() => void onAdd(songAsset)}
                              >
                                <PlaylistAddRounded fontSize="small" />
                              </IconButton>
                            </span>
                          </Tooltip>
                        )}
                        <Tooltip title="删除记录">
                          <span>
                            <IconButton
                              size="small"
                              disabled={busy}
                              aria-label="删除记录"
                              onClick={() => void command("remove", { entry_id: entry.id })}
                            >
                              <DeleteOutlineRounded fontSize="small" />
                            </IconButton>
                          </span>
                        </Tooltip>
                      </Stack>
                    </div>
                  );
                })
              )}
            </Stack>
          )}
        </section>
      </div>

      {queue && actions && actionIndex >= 0 && (
        <Menu open anchorEl={actions.anchor} onClose={() => setActions(undefined)}
          onClick={() => setActions(undefined)} slotProps={{ list: { "aria-label": "排序或移除" } }}>
          <MenuItem disabled={busy || actionIndex === 0}
            onClick={() => void command("reorder", { order: pinEntry(queue.entries, actions.id) })}>
            <VerticalAlignTopRounded fontSize="small" sx={{ mr: 1 }} />置顶
          </MenuItem>
          <MenuItem disabled={busy || actionIndex === 0}
            onClick={() => void command("reorder", { order: moveQueuedEntry(queue.entries, actions.id, -1) })}>
            <ArrowUpwardRounded fontSize="small" sx={{ mr: 1 }} />上移
          </MenuItem>
          <MenuItem disabled={busy || actionIndex === queuedEntries.length - 1}
            onClick={() => void command("reorder", { order: moveQueuedEntry(queue.entries, actions.id, 1) })}>
            <ArrowDownwardRounded fontSize="small" sx={{ mr: 1 }} />下移
          </MenuItem>
          <MenuItem disabled={busy} sx={{ color: "error.main" }}
            onClick={() => void command("remove", { entry_id: actions.id })}>
            <DeleteOutlineRounded fontSize="small" sx={{ mr: 1 }} />从队列移除
          </MenuItem>
        </Menu>
      )}

      <RoomConnections
        open={dialog === "connections" && !suspended}
        onClose={() => setDialog(undefined)}
        clock={clock}
        capabilities={capabilities}
        asset={current?.status === "current" ? playable : undefined}
        assets={assets}
        jobs={jobs}
        onJob={onJob}
        preflight={preflight}
        onRefresh={onRefresh}
      />

      <Dialog open={dialog === "clear"} onClose={() => setDialog(undefined)} fullWidth maxWidth="xs">
        <DialogTitle>清空历史记录？</DialogTitle>
        <DialogContent>将删除 {historyEntries.length} 条演唱、跳过与婉拒记录。曲库与待唱队列会保留。</DialogContent>
        <DialogActions>
          <Button autoFocus onClick={() => setDialog(undefined)}>取消</Button>
          <Button color="error" variant="contained" disabled={busy} onClick={() => {
            setDialog(undefined);
            void clearHistory();
          }}>清空历史</Button>
        </DialogActions>
      </Dialog>

      <Dialog open={dialog === "picker"} onClose={() => !busy && setDialog(undefined)} fullWidth maxWidth="sm">
        <DialogTitle>从曲库点歌</DialogTitle>
        <DialogContent>
          {problem}
          <TextField
            autoFocus
            fullWidth
            type="search"
            size="small"
            label="搜索歌名或歌手"
            value={query}
            onChange={(event) => setQuery(event.target.value)}
            sx={{ my: 1 }}
          />
          <Stack spacing={1} sx={{ mt: 1.5, maxHeight: 380, overflowY: "auto" }}>
            {matchingSongs.map((song) => (
              <Stack
                direction="row"
                key={song.id}
                sx={{ justifyContent: "space-between", gap: 1, alignItems: "center", py: 0.5 }}
              >
                <div style={{ minWidth: 0 }}>
                  <Typography variant="subtitle2" noWrap>
                    {song.title}
                  </Typography>
                  <Typography variant="caption" color="text.secondary">
                    {song.artist && `${song.artist} · `}{song.has_stems ? "可切换伴奏" : "原声媒体"}
                    {song.cue_count ? ` · ${song.cue_count} 句歌词` : ""}
                  </Typography>
                </div>
                <Button
                  variant={current ? "outlined" : "contained"}
                  size="small"
                  disabled={busy}
                  onClick={() => void quickPickAndStart(song)}
                  sx={{ whiteSpace: "nowrap", flexShrink: 0 }}
                >
                  {current ? "加入队列" : "立即开唱"}
                </Button>
              </Stack>
            ))}
            {!matchingSongs.length && (
              <Typography variant="body2" color="text.secondary" sx={{ py: 2, textAlign: "center" }}>
                {hasAvailableSource(capabilities)
                  ? "没有找到匹配的歌曲，可前往曲库粘贴视频链接或上传本地歌曲添加新歌。"
                  : "没有找到匹配的歌曲，可前往曲库上传本地音视频添加新歌。"}
              </Typography>
            )}
          </Stack>
        </DialogContent>
        <DialogActions>
          <Button disabled={busy} onClick={() => { setDialog(undefined); goLibrary(); }}>去曲库添加新歌</Button>
          <Button disabled={busy} onClick={() => setDialog(undefined)}>
            关闭
          </Button>
        </DialogActions>
      </Dialog>

      <Dialog open={Boolean(editing)} onClose={() => !busy && setEditing(undefined)} fullWidth maxWidth="sm">
        <DialogTitle sx={{ overflowWrap: "anywhere" }}>本次调音 · {editingAsset?.title}</DialogTitle>
        <DialogContent>
          <Stack spacing={2} sx={{ pt: 1 }}>
            {problem}
            <TextField
              size="small"
              label="演唱者昵称（选填）"
              slotProps={{ htmlInput: { maxLength: 80 } }}
              value={editing?.singer || ""}
              onChange={(e) => setEditing((v) => v && { ...v, singer: e.target.value })}
            />
            <div className="option-grid">
              <TextField
                size="small"
                type="number"
                label="升降调（半音）"
                disabled={!canMix}
                value={editing?.key ?? 0}
                slotProps={{ htmlInput: { min: -12, max: 12 } }}
                onChange={(e) => setEditing((v) => v && { ...v, key: Number(e.target.value) })}
              />
              <TextField
                size="small"
                type="number"
                label="速度倍率"
                value={editing?.rate ?? 1}
                slotProps={{ htmlInput: { min: 0.5, max: 1.5, step: 0.05 } }}
                onChange={(e) => setEditing((v) => v && { ...v, rate: Number(e.target.value) })}
              />
            </div>

            {canMix ? <div>
              <Stack direction="row" sx={{ justifyContent: "space-between", alignItems: "center", mb: 1 }}>
                <Typography variant="subtitle2">伴唱声部组合</Typography>
                <Button size="small" onClick={() => setEditing((v) => v && { ...v, gains: {} })}>
                  使用歌曲默认配置
                </Button>
              </Stack>
              {stemLoading && (
                <Typography variant="caption" color="text.secondary">
                  正在检查可用音轨…
                </Typography>
              )}
              <Stack direction="row" sx={{ gap: 1, flexWrap: "wrap", mb: 1.5 }}>
                {trackPresets.map((preset) => (
                  <Button
                    key={preset.label}
                    size="small"
                    variant="outlined"
                    disabled={
                      stemLoading || preset.ids.some((id) => !stems.some((stem) => stem.id === id && stem.available))
                    }
                    onClick={() =>
                      setEditing((v) => v && { ...v, gains: Object.fromEntries(preset.ids.map((id) => [id, 0])) })
                    }
                  >
                    {preset.label}
                  </Button>
                ))}
              </Stack>
              {stems
                .filter((stem) => stem.available)
                .map((stem) => (
                  <Stack key={stem.id} spacing={0.5}>
                    <FormControlLabel
                      label={stem.label}
                      control={
                        <Checkbox
                          checked={editing?.gains[stem.id] !== undefined}
                          onChange={(_, checked) =>
                            setEditing((value) => {
                              if (!value) return value;
                              const gains = { ...value.gains };
                              if (checked) gains[stem.id] = 0;
                              else delete gains[stem.id];
                              return { ...value, gains };
                            })
                          }
                        />
                      }
                    />
                    <Slider
                      aria-label={`${stem.label} 增益 dB`}
                      min={-60}
                      max={12}
                      step={1}
                      value={editing?.gains[stem.id] ?? 0}
                      valueLabelDisplay="auto"
                      disabled={editing?.gains[stem.id] === undefined}
                      onChange={(_, gain) =>
                        setEditing((v) => v && { ...v, gains: { ...v.gains, [stem.id]: gain as number } })
                      }
                    />
                  </Stack>
                ))}
            </div> : (
              <Typography variant="body2" color="text.secondary">升降调和伴唱声部仅适用于歌曲工程。</Typography>
            )}
          </Stack>
        </DialogContent>
        <DialogActions>
          <Button disabled={busy} onClick={() => setEditing(undefined)}>
            取消
          </Button>
          <Button
            variant="contained"
            disabled={busy}
            onClick={async () => {
              if (!editing) return;
              const saved = await command("update", {
                entry_id: editing.id,
                entry: {
                  asset_id: editing.asset_id,
                  singer: editing.singer,
                  key: editing.key,
                  rate: editing.rate,
                  gains: editing.gains,
                },
              });
              if (saved) setEditing(undefined);
            }}
          >
            保存演唱调音
          </Button>
        </DialogActions>
      </Dialog>
    </div>
  );
}

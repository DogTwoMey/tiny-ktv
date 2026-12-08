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
  Slider,
  Snackbar,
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
  CheckCircleOutlineRounded,
  CheckRounded,
  ClearAllRounded,
  DeleteOutlineRounded,
  DragIndicatorRounded,
  LibraryMusicRounded,
  MicRounded,
  PlayArrowRounded,
  PlaylistAddRounded,
  QrCode2Rounded,
  ReplayRounded,
  SkipNextRounded,
  SkipPreviousRounded,
  TuneRounded,
  VerticalAlignTopRounded,
} from "@mui/icons-material";
import { ApiError, api, del, post } from "../../api";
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
import CastPanel from "./CastPanel";
import OutputControls from "./OutputControls";

interface PartySession {
  id: string;
  expires: number;
  url?: string;
  qr?: string;
}

interface Props {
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
}

export default function PartyRoom({
  assets,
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
}: Props) {
  const [project, setProject] = useState<Project | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [editing, setEditing] = useState<SingingEntry>();
  const [stems, setStems] = useState<{ id: string; label: string; available: boolean }[]>([]);
  const [stemLoading, setStemLoading] = useState(false);
  const [choosing, setChoosing] = useState(false);
  const [query, setQuery] = useState("");
  const [joining, setJoining] = useState<PartySession>();
  const [autoPlayId, setAutoPlayId] = useState("");
  const [showCast, setShowCast] = useState(false);
  const [queueTab, setQueueTab] = useState<"queue" | "history">("queue");
  const [seekCmd, setSeekCmd] = useState<{ time: number; key: number }>();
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
  const historyEntries = useMemo(
    () => entries.filter((e) => ["completed", "skipped", "rejected"].includes(e.status)).reverse(),
    [entries],
  );

  const assetTitle = (assetId?: string) => assets.find((a) => a.id === assetId)?.title || "歌曲已被移除";
  const source = assets.find((a) => a.id === current?.asset_id);
  const playable =
    assets.find((a) => a.id === current?.prepared_asset_id) || (current?.prepared_asset_id ? undefined : source);
  const singableSongs = libraryProjects(assets).filter((a) => a.kind !== "bundle");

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
        return undefined;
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
    if (target?.status === "queued" && !inFlight.current) {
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
    if (saved) return;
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

  const replayCurrent = () => {
    setSeekCmd((prev) => ({ time: 0, key: (prev?.key ?? 0) + 1 }));
  };

  const quickPickAndStart = async (song: Asset) => {
    setBusy(true);
    setError("");
    try {
      const saved = await onAdd(song);
      if (!saved) return;
      setChoosing(false);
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
    let active = true;
    setProject(null);
    if (source?.kind === "project") {
      void api<Project>(`/assets/${source.id}/project`)
        .then((p) => {
          if (active) setProject(p);
        })
        .catch((cause) => {
          if (active) setError((cause as Error).message);
        });
    }
    setCurrentId(source?.id || "");
    return () => {
      active = false;
    };
  }, [current?.id, source?.id]);

  useEffect(() => {
    let active = true;
    setStems([]);
    const target = assets.find((item) => item.id === editing?.asset_id);
    if (target?.kind !== "project") {
      setStemLoading(false);
      return;
    }
    setStemLoading(true);
    void api<{ stems: typeof stems }>(`/assets/${target.id}/production`)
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
  }, [editing?.asset_id, assets]);

  useEffect(() => {
    if (suspended) setAutoPlayId("");
  }, [suspended]);

  useEffect(() => {
    clock.current = { time: 0, playing: false, rate: current?.rate || 1 };
    setSeekCmd(undefined);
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

  useEffect(() => {
    void api<PartySession[]>("/party/sessions")
      .then((list) => {
        if (list[0]) setJoining(list[0]);
      })
      .catch(() => {});
  }, []);
  // #endregion

  const activeQueueBadge = (current ? 1 : 0) + queuedEntries.length + pendingEntries.length;

  return (
    <div className="stage-page page-enter">
      <div className="section-heading">
        <div>
          <Typography variant="h4">KTV 欢唱房</Typography>
          <Typography color="text.secondary">
            实时消原唱跟唱、多人排队点歌、手机扫码点歌台与双屏/包厢大屏投屏。
          </Typography>
        </div>
        <Stack direction="row" spacing={1}>
          <Button variant="outlined" startIcon={<CastConnectedRounded />} onClick={() => setShowCast((v) => !v)}>
            {showCast ? "收起包厢投屏" : "连接包厢大屏"}
          </Button>
          <Button variant="contained" startIcon={<PlaylistAddRounded />} onClick={() => setChoosing(true)}>
            点歌选曲
          </Button>
        </Stack>
      </div>

      {error && (
        <Alert severity="error" sx={{ mb: 2 }} onClose={() => setError("")}>
          {error}
        </Alert>
      )}

      <div className="stage-grid">
        <Stack spacing={2.5}>
          {current ? (
            <div className="panel stage-now-header">
              <div className="stage-now-meta">
                <Stack direction="row" spacing={1} sx={{ alignItems: "center", flexWrap: "wrap", mb: 0.75 }}>
                  <Chip
                    size="small"
                    color="secondary"
                    icon={<MicRounded />}
                    label={current.status === "preparing" ? "正在准备" : "正在演唱"}
                  />
                  {current.singer && <Chip size="small" variant="outlined" label={`演唱：${current.singer}`} />}
                  <Chip
                    size="small"
                    variant="outlined"
                    label={`${current.key === 0 ? "原调" : `${current.key > 0 ? "+" : ""}${current.key} 半音`} · ${current.rate}×`}
                  />
                  {nextSong && (
                    <Typography variant="caption" color="text.secondary" noWrap sx={{ maxWidth: 260 }}>
                      下一首：{assetTitle(nextSong.asset_id)}
                    </Typography>
                  )}
                </Stack>
                <Typography variant="h5" noWrap>
                  {source?.title || "正在准备曲目…"}
                </Typography>
              </div>

              <div className="stage-transport">
                <Stack direction="row" spacing={1} sx={{ flexWrap: "wrap", alignItems: "center" }}>
                  <Tooltip title={prevSong ? `上一首：${assetTitle(prevSong.asset_id)}` : "暂无上一首"}>
                    <span>
                      <Button
                        size="small"
                        variant="outlined"
                        startIcon={<SkipPreviousRounded />}
                        disabled={busy || !prevSong}
                        onClick={() => void goPrevious()}
                      >
                        上一首
                      </Button>
                    </span>
                  </Tooltip>
                  <Tooltip title="从头重唱当前歌曲">
                    <span>
                      <Button
                        size="small"
                        variant="outlined"
                        startIcon={<ReplayRounded />}
                        disabled={busy || current.status !== "current"}
                        onClick={replayCurrent}
                      >
                        重唱
                      </Button>
                    </span>
                  </Tooltip>
                  <Tooltip title={nextSong ? `切到下一首：${assetTitle(nextSong.asset_id)}` : "结束当前演唱"}>
                    <span>
                      <Button
                        size="small"
                        variant="contained"
                        startIcon={<SkipNextRounded />}
                        disabled={busy}
                        onClick={() => void finishCurrent("skip", true)}
                      >
                        {nextSong ? "切歌 / 下一首" : "结束本首"}
                      </Button>
                    </span>
                  </Tooltip>
                  <Button
                    size="small"
                    variant="outlined"
                    startIcon={<CheckCircleOutlineRounded />}
                    disabled={busy}
                    onClick={() => void finishCurrent("finish", true)}
                  >
                    唱完切下首
                  </Button>
                </Stack>

                <Stack direction="row" spacing={1} sx={{ flexWrap: "wrap", alignItems: "center" }}>
                  <Button
                    size="small"
                    startIcon={<TuneRounded />}
                    disabled={busy}
                    onClick={() => setEditing({ ...current, gains: { ...current.gains } })}
                  >
                    升降调 / 调音
                  </Button>
                  {source && source.kind !== "bundle" && (
                    <Button size="small" onClick={() => onOpenStudio(source)}>
                      进工作台调伴奏/歌词
                    </Button>
                  )}
                </Stack>
              </div>
            </div>
          ) : (
            <div className="panel empty-state">
              <MicRounded sx={{ fontSize: 44, color: "secondary.main" }} />
              <Typography variant="h5">
                {nextSong ? "队列中已有待唱歌曲" : "舞台已就绪，点一首歌开唱吧"}
              </Typography>
              <Typography color="text.secondary">
                {nextSong
                  ? `下一首准备开唱：${assetTitle(nextSong.asset_id)}`
                  : singableSongs.length
                    ? "从下方快速选一首曲库里的歌立即开唱，或让朋友用手机扫码点歌。"
                    : hasAvailableSource(capabilities)
                      ? "曲库里还没有歌曲，先去曲库粘贴视频链接或上传本地歌曲吧。"
                      : "曲库里还没有歌曲，先去曲库上传本地音视频歌曲吧。"}
              </Typography>

              {(nextSong || prevSong) && (
                <Stack direction="row" spacing={1} sx={{ flexWrap: "wrap", justifyContent: "center", mt: 1 }}>
                  {prevSong && (
                    <Button
                      variant="outlined"
                      startIcon={<SkipPreviousRounded />}
                      disabled={busy}
                      onClick={() => void goPrevious()}
                    >
                      返回上一首：{assetTitle(prevSong.asset_id)}
                    </Button>
                  )}
                  {nextSong && (
                    <Button
                      variant="contained"
                      startIcon={<PlayArrowRounded />}
                      disabled={busy}
                      onClick={() => void startEntry(nextSong.id)}
                    >
                      开始演唱：{assetTitle(nextSong.asset_id)}
                    </Button>
                  )}
                </Stack>
              )}

              {singableSongs.length > 0 ? (
                <Stack direction="row" sx={{ gap: 1, flexWrap: "wrap", justifyContent: "center", mt: 1 }}>
                  {singableSongs.slice(0, 4).map((song) => (
                    <Button
                      key={song.id}
                      variant="outlined"
                      size="small"
                      startIcon={<PlayArrowRounded />}
                      disabled={busy}
                      onClick={() => void quickPickAndStart(song)}
                    >
                      {song.title}
                    </Button>
                  ))}
                  <Button variant={nextSong ? "text" : "contained"} size="small" onClick={() => setChoosing(true)}>
                    查看全部 {singableSongs.length} 首…
                  </Button>
                </Stack>
              ) : (
                <Button variant="contained" startIcon={<LibraryMusicRounded />} onClick={goLibrary}>
                  前往曲库添加第一首歌
                </Button>
              )}
            </div>
          )}

          {current?.status === "preparing" && (
            <Alert severity="info">正在为本次演唱实时合成升降调与伴唱音轨，请稍候几秒…</Alert>
          )}

          {current?.status === "current" && playable && (source?.kind !== "project" || project) && (
            <Player
              key={current.id}
              asset={playable}
              project={project}
              settings={settings}
              seek={seekCmd}
              initialTime={0}
              initialRate={current.rate}
              autoPlay={!suspended && (autoPlayId === current.id || autoPlayEntry === current.id)}
              suspended={suspended}
              keyboardEnabled={keyboardEnabled}
              onClock={(value) => {
                clock.current = value;
              }}
              onEnded={() => void finishCurrent("finish", settings.auto_play_next)}
            />
          )}

          <OutputControls asset={current?.status === "current" ? playable : undefined} clock={clock} />

          {showCast && <CastPanel asset={current?.status === "current" ? playable : undefined} assets={assets} />}

          {/* Mobile Guest Jukebox Card */}
          <section className="panel" style={{ padding: 20 }}>
            <div className="section-heading">
              <Stack direction="row" spacing={1} sx={{ alignItems: "center" }}>
                <QrCode2Rounded color="secondary" />
                <div>
                  <Typography variant="h6">手机扫码点歌台</Typography>
                  <Typography variant="body2" color="text.secondary">
                    朋友无需安装任何 App，用微信或系统相机扫码即可搜歌、点歌、选升降调。
                  </Typography>
                </div>
              </Stack>
              <Button
                variant="outlined"
                size="small"
                disabled={busy || capabilities.lan === false}
                onClick={async () => {
                  setBusy(true);
                  setError("");
                  try {
                    const session = await post<PartySession>("/party/sessions");
                    setJoining(session);
                  } catch (cause) {
                    setError((cause as Error).message);
                  } finally {
                    setBusy(false);
                  }
                }}
              >
                生成点歌二维码
              </Button>
            </div>

            {capabilities.lan === false ? (
              <Alert severity="info">
                当前以单机模式（127.0.0.1）运行，仅供本机浏览器使用。如需让同一 Wi-Fi 下的手机扫码点歌，请使用{" "}
                <code>start.cmd --lan</code> 启动服务。
              </Alert>
            ) : joining?.qr ? (
              <Stack direction={{ xs: "column", sm: "row" }} spacing={2.5} sx={{ alignItems: "center", mt: 1 }}>
                <img
                  src={joining.qr}
                  alt="手机扫码点歌二维码"
                  width={168}
                  height={168}
                  style={{ borderRadius: 12, background: "#fff", padding: 8 }}
                />
                <Stack spacing={1} sx={{ flex: 1, width: "100%" }}>
                  <TextField
                    size="small"
                    fullWidth
                    label="点歌台网页链接"
                    value={joining.url || ""}
                    slotProps={{ input: { readOnly: true } }}
                  />
                  <Typography variant="caption" color="text.secondary">
                    有效至 {new Date(joining.expires * 1000).toLocaleTimeString()} · 来宾仅能浏览曲库与提交点歌，无法修改主机文件。
                  </Typography>
                  <Button
                    size="small"
                    color="warning"
                    sx={{ alignSelf: "flex-start" }}
                    onClick={async () => {
                      try {
                        await del(`/party/sessions/${joining.id}`);
                        setJoining(undefined);
                      } catch (cause) {
                        setError((cause as Error).message);
                      }
                    }}
                  >
                    关闭此点歌二维码
                  </Button>
                </Stack>
              </Stack>
            ) : null}
          </section>
        </Stack>

        {/* Right Column: Mainstream KTV Queue Panel */}
        <section className="panel queue-panel">
          <div className="section-heading" style={{ marginBottom: 8 }}>
            <div>
              <Typography variant="h6">已点歌曲（{activeQueueBadge}）</Typography>
              <Typography variant="caption" color="text.secondary">
                支持拖动切换位置、一键置顶顶歌与单曲调音
              </Typography>
            </div>
            <Button size="small" variant="outlined" onClick={() => setChoosing(true)}>
              + 点歌
            </Button>
          </div>

          <Tabs
            value={queueTab}
            onChange={(_, value: "queue" | "history") => setQueueTab(value)}
            variant="fullWidth"
            className="queue-tabs"
          >
            <Tab value="queue" label={`待唱队列 (${activeQueueBadge})`} />
            <Tab value="history" label={`已唱历史 (${historyEntries.length})`} />
          </Tabs>

          {!queue ? (
            <Typography variant="body2" color="text.secondary" sx={{ py: 3, textAlign: "center" }}>
              正在同步点歌队列…
            </Typography>
          ) : queueTab === "queue" ? (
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

              {current && (
                <div className="queue-row queue-row-current">
                  <div className="queue-song">
                    <Stack direction="row" spacing={0.75} sx={{ alignItems: "center" }}>
                      <Chip size="small" color="secondary" label={current.status === "preparing" ? "准备中" : "演唱中"} />
                      <span className="queue-song-title">{assetTitle(current.asset_id)}</span>
                    </Stack>
                    <small>
                      {current.singer ? `${current.singer} · ` : ""}
                      {current.key === 0 ? "原调" : `${current.key > 0 ? "+" : ""}${current.key} 半音`}
                      {current.rate !== 1 ? ` · ${current.rate}×` : ""}
                    </small>
                  </div>
                  <Tooltip title="升降调 / 调音">
                    <span>
                      <IconButton
                        size="small"
                        disabled={busy}
                        onClick={() => setEditing({ ...current, gains: { ...current.gains } })}
                      >
                        <TuneRounded fontSize="small" />
                      </IconButton>
                    </span>
                  </Tooltip>
                </div>
              )}

              {queuedEntries.length === 0 ? (
                <Typography variant="body2" color="text.secondary" sx={{ py: 3, textAlign: "center" }}>
                  {current ? "暂无下一首待唱歌曲，点击「+ 点歌」继续排歌。" : "待唱队列为空，点击「点歌选曲」添加歌曲。"}
                </Typography>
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
                          <span>
                            {qIndex === 0 ? "下一首 · " : `${qIndex + 1}. `}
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
                          <Tooltip title={qIndex === 0 ? "已是下一首" : "置顶（设为下一首）"}>
                            <span>
                              <IconButton
                                size="small"
                                color={qIndex === 0 ? "default" : "primary"}
                                disabled={busy || qIndex === 0}
                                aria-label="置顶"
                                onClick={() => void command("reorder", { order: pinEntry(queue.entries, entry.id) })}
                              >
                                <VerticalAlignTopRounded fontSize="small" />
                              </IconButton>
                            </span>
                          </Tooltip>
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
                          <Tooltip title="上移">
                            <span>
                              <IconButton
                                size="small"
                                disabled={busy || qIndex === 0}
                                aria-label="上移"
                                onClick={() => void command("reorder", { order: moveQueuedEntry(queue.entries, entry.id, -1) })}
                              >
                                <ArrowUpwardRounded fontSize="small" />
                              </IconButton>
                            </span>
                          </Tooltip>
                          <Tooltip title="下移">
                            <span>
                              <IconButton
                                size="small"
                                disabled={busy || qIndex === queuedEntries.length - 1}
                                aria-label="下移"
                                onClick={() => void command("reorder", { order: moveQueuedEntry(queue.entries, entry.id, 1) })}
                              >
                                <ArrowDownwardRounded fontSize="small" />
                              </IconButton>
                            </span>
                          </Tooltip>
                          <Tooltip title="从队列移除">
                            <span>
                              <IconButton
                                size="small"
                                disabled={busy}
                                aria-label="移除"
                                onClick={() => void command("remove", { entry_id: entry.id })}
                              >
                                <DeleteOutlineRounded fontSize="small" />
                              </IconButton>
                            </span>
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
                  <Typography variant="caption" color="text.secondary">
                    按最近演唱顺序排列
                  </Typography>
                  <Button
                    size="small"
                    color="inherit"
                    startIcon={<ClearAllRounded />}
                    disabled={busy}
                    onClick={() => void clearHistory()}
                  >
                    清空已唱
                  </Button>
                </Stack>
              )}

              {historyEntries.length === 0 ? (
                <Typography variant="body2" color="text.secondary" sx={{ py: 3, textAlign: "center" }}>
                  还没有已唱或跳过的歌曲。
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

      {/* Song Picker Dialog */}
      <Dialog open={choosing} onClose={() => !busy && setChoosing(false)} fullWidth maxWidth="sm">
        <DialogTitle>从曲库点歌</DialogTitle>
        <DialogContent>
          <TextField
            fullWidth
            size="small"
            placeholder="输入歌名搜索…"
            value={query}
            onChange={(event) => setQuery(event.target.value)}
            sx={{ my: 1 }}
          />
          <Stack spacing={1} sx={{ mt: 1.5, maxHeight: 380, overflowY: "auto" }}>
            {singableSongs
              .filter((song) => song.title.toLocaleLowerCase().includes(query.toLocaleLowerCase()))
              .map((song) => (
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
                      {song.has_stems ? "支持消原唱伴奏" : "原声媒体"}
                      {song.cue_count ? ` · ${song.cue_count} 句歌词` : ""}
                    </Typography>
                  </div>
                  <Button
                    variant={current ? "outlined" : "contained"}
                    size="small"
                    disabled={busy}
                    onClick={() => void quickPickAndStart(song)}
                    sx={{ whiteSpace: "nowrap" }}
                  >
                    {current ? "加入队列" : "立即开唱"}
                  </Button>
                </Stack>
              ))}
            {!singableSongs.some((song) => song.title.toLocaleLowerCase().includes(query.toLocaleLowerCase())) && (
              <Typography variant="body2" color="text.secondary" sx={{ py: 2, textAlign: "center" }}>
                {hasAvailableSource(capabilities)
                  ? "没有找到匹配的歌曲，可前往曲库粘贴视频链接或上传本地歌曲添加新歌。"
                  : "没有找到匹配的歌曲，可前往曲库上传本地音视频添加新歌。"}
              </Typography>
            )}
          </Stack>
        </DialogContent>
        <DialogActions>
          <Button onClick={goLibrary}>去曲库添加新歌</Button>
          <Button disabled={busy} onClick={() => setChoosing(false)}>
            关闭
          </Button>
        </DialogActions>
      </Dialog>

      {/* Per-Singer Entry Tuning Dialog */}
      <Dialog open={Boolean(editing)} onClose={() => !busy && setEditing(undefined)} fullWidth maxWidth="sm">
        <DialogTitle>本次演唱专属调音</DialogTitle>
        <DialogContent>
          <Stack spacing={2} sx={{ pt: 1 }}>
            <TextField
              size="small"
              label="演唱者昵称（选填）"
              value={editing?.singer || ""}
              onChange={(e) => setEditing((v) => v && { ...v, singer: e.target.value })}
            />
            <div className="option-grid">
              <TextField
                size="small"
                type="number"
                label="升降调（半音）"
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

            <div>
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
            </div>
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

      <Snackbar
        open={Boolean(error)}
        autoHideDuration={6000}
        onClose={() => setError("")}
        anchorOrigin={{ vertical: "bottom", horizontal: "center" }}
      >
        <Alert severity="error" variant="filled" onClose={() => setError("")}>
          {error}
        </Alert>
      </Snackbar>
    </div>
  );
}

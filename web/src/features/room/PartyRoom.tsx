import { useEffect, useRef, useState } from "react";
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
  Stack,
  TextField,
  Tooltip,
  Typography,
} from "@mui/material";
import {
  ArrowDownwardRounded,
  ArrowUpwardRounded,
  CastConnectedRounded,
  CheckRounded,
  DeleteOutlineRounded,
  LibraryMusicRounded,
  MicRounded,
  PlayArrowRounded,
  PlaylistAddRounded,
  QrCode2Rounded,
  SkipNextRounded,
  TuneRounded,
} from "@mui/icons-material";
import { api, del, post } from "../../api";
import CastPanel from "../../CastPanel";
import { libraryProjects } from "../../jobs";
import type { PlaybackClock } from "../../output";
import OutputControls from "../../OutputControls";
import { moveEntry, newRequestId, singingStatus, type SingingEntry, type SingingQueue } from "../../party";
import Player from "../../Player";
import { trackPresets } from "../../trackAudio";
import type { Asset, Project, Settings, StudioCapabilities } from "../../types";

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
  const [sessions, setSessions] = useState<PartySession[]>([]);
  const [joining, setJoining] = useState<PartySession>();
  const [autoPlayId, setAutoPlayId] = useState("");
  const [showCast, setShowCast] = useState(false);

  const pendingCommand = useRef<{ key: string; requestId: string } | null>(null);
  const inFlight = useRef(false);
  const clock = useRef<PlaybackClock>({ time: 0, playing: false, rate: 1 });

  const current = queue?.entries.find((e) => e.status === "current" || e.status === "preparing");
  const source = assets.find((a) => a.id === current?.asset_id);
  const playable = assets.find((a) => a.id === current?.prepared_asset_id) || (current?.prepared_asset_id ? undefined : source);
  const singableSongs = libraryProjects(assets).filter((a) => a.kind !== "bundle");

  const command = async (operation: string, values: Record<string, unknown> = {}) => {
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
      setError((cause as Error).message);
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
        setSessions(list);
        if (list[0]) setJoining(list[0]);
      })
      .catch(() => {});
  }, []);

  const finishCurrent = async (operation: "finish" | "skip", advance = false) => {
    if (!current) return;
    if (advance) {
      setAutoPlayId(queue?.entries.find((e) => e.status === "queued")?.id || "");
    }
    await command(operation, { entry_id: current.id, advance });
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
              <div style={{ minWidth: 0 }}>
                <Stack direction="row" spacing={1} sx={{ alignItems: "center", mb: 0.5 }}>
                  <Chip size="small" color="secondary" icon={<MicRounded />} label="正在演唱" />
                  {current.singer && <Chip size="small" variant="outlined" label={`演唱：${current.singer}`} />}
                  <Chip
                    size="small"
                    variant="outlined"
                    label={`${current.key === 0 ? "原调" : `${current.key > 0 ? "+" : ""}${current.key} 半音`} · ${current.rate}×`}
                  />
                </Stack>
                <Typography variant="h5" noWrap>
                  {source?.title || "正在准备曲目…"}
                </Typography>
              </div>

              <Stack direction="row" spacing={1} sx={{ flexWrap: "wrap" }}>
                {source && source.kind !== "bundle" && (
                  <Button size="small" startIcon={<TuneRounded />} onClick={() => onOpenStudio(source)}>
                    进工作台调伴奏/歌词
                  </Button>
                )}
                <Button size="small" disabled={busy} onClick={() => setEditing({ ...current, gains: { ...current.gains } })}>
                  升降调 / 调音
                </Button>
                <Button size="small" variant="outlined" disabled={busy} onClick={() => void finishCurrent("finish", true)}>
                  唱完切下一首
                </Button>
                <Button
                  size="small"
                  variant="contained"
                  startIcon={<SkipNextRounded />}
                  disabled={busy}
                  onClick={() => void finishCurrent("skip", true)}
                >
                  跳过本首
                </Button>
              </Stack>
            </div>
          ) : (
            <div className="panel empty-state">
              <MicRounded sx={{ fontSize: 44, color: "secondary.main" }} />
              <Typography variant="h5">舞台已就绪，点一首歌开唱吧</Typography>
              <Typography color="text.secondary">
                {singableSongs.length
                  ? "从下方快速选一首曲库里的歌立即开唱，或让朋友用手机扫码点歌。"
                  : "曲库里还没有歌曲，先去曲库粘贴一个 B 站视频或上传本地歌曲吧。"}
              </Typography>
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
                  <Button variant="contained" size="small" onClick={() => setChoosing(true)}>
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
              initialTime={0}
              initialRate={current.rate}
              outputControls={false}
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
                    setSessions((prev) => [...prev.filter((s) => s.id !== session.id), session]);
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
                        setSessions((v) => v.filter((item) => item.id !== joining.id));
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

        {/* Right Column: Singing Queue */}
        <section className="panel queue-panel">
          <div className="section-heading">
            <div>
              <Typography variant="h6">已点歌曲（{queue?.entries.length || 0}）</Typography>
              <Typography variant="caption" color="text.secondary">
                点歌后点击列表中的「调音」可为每位演唱者单独预设升降调与伴唱轨
              </Typography>
            </div>
            <Button size="small" onClick={() => setChoosing(true)}>
              + 点歌
            </Button>
          </div>

          {!queue ? (
            <Typography variant="body2" color="text.secondary">
              正在同步点歌队列…
            </Typography>
          ) : !queue.entries.length ? (
            <Typography variant="body2" color="text.secondary" sx={{ py: 3, textAlign: "center" }}>
              队列为空，点击右上角「点歌选曲」添加歌曲。
            </Typography>
          ) : (
            <Stack spacing={1}>
              {queue.entries.map((entry, index) => {
                const songTitle = assets.find((a) => a.id === entry.asset_id)?.title || "歌曲已被移除";
                return (
                  <div className="queue-row" key={entry.id}>
                    <div className="queue-song">
                      <span>
                        {index + 1}. {songTitle}
                      </span>
                      <small>
                        {entry.singer ? `${entry.singer} · ` : ""}
                        {singingStatus[entry.status]}
                        {entry.key !== 0 ? ` · ${entry.key > 0 ? "+" : ""}${entry.key} 半音` : ""}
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

                    <Stack direction="row" spacing={0.5} sx={{ alignItems: "center", flexWrap: "wrap" }}>
                      {entry.status === "pending" && (
                        <>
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
                        </>
                      )}

                      {entry.status === "queued" && (
                        <>
                          {!current && (
                            <Button
                              size="small"
                              variant="contained"
                              disabled={busy || !entry.available}
                              onClick={() => {
                                setAutoPlayId(entry.id);
                                void command("start", { entry_id: entry.id });
                              }}
                            >
                              开唱
                            </Button>
                          )}
                          <Button size="small" disabled={busy} onClick={() => setEditing({ ...entry, gains: { ...entry.gains } })}>
                            调音
                          </Button>
                        </>
                      )}

                      <Tooltip title="上移优先">
                        <span>
                          <IconButton
                            size="small"
                            disabled={busy || index === 0}
                            onClick={() => void command("reorder", { order: moveEntry(queue.entries, entry.id, -1) })}
                          >
                            <ArrowUpwardRounded fontSize="small" />
                          </IconButton>
                        </span>
                      </Tooltip>
                      <Tooltip title="下移">
                        <span>
                          <IconButton
                            size="small"
                            disabled={busy || index === queue.entries.length - 1}
                            onClick={() => void command("reorder", { order: moveEntry(queue.entries, entry.id, 1) })}
                          >
                            <ArrowDownwardRounded fontSize="small" />
                          </IconButton>
                        </span>
                      </Tooltip>
                      <Tooltip title="从队列移除">
                        <span>
                          <IconButton
                            size="small"
                            disabled={busy || ["current", "preparing"].includes(entry.status)}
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
                没有找到匹配的歌曲，可前往曲库粘贴视频链接添加新歌。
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
    </div>
  );
}

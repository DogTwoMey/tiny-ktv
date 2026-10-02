import {
  lazy,
  Suspense,
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import {
  Alert,
  Badge,
  Button,
  Chip,
  CircularProgress,
  CssBaseline,
  Dialog,
  DialogActions,
  DialogContent,
  DialogTitle,
  IconButton,
  LinearProgress,
  MenuItem,
  Stack,
  TextField,
  ThemeProvider,
  Tooltip,
  Typography,
  createTheme,
  useMediaQuery,
} from "@mui/material";
import {
  AddRounded,
  ArrowDownwardRounded,
  ArrowForwardRounded,
  ArrowUpwardRounded,
  AudiotrackRounded,
  AutoAwesomeRounded,
  CastConnectedRounded,
  CastRounded,
  CheckCircleOutlineRounded,
  CloseRounded,
  CloudUploadOutlined,
  DownloadRounded,
  EditNoteRounded,
  EqualizerRounded,
  GraphicEqRounded,
  LibraryMusicRounded,
  LinkRounded,
  MoreHorizRounded,
  PauseRounded,
  PlayArrowRounded,
  PlaylistAddRounded,
  QueueMusicRounded,
  RadioButtonCheckedRounded,
  SearchRounded,
  SettingsOutlined,
  StopRounded,
} from "@mui/icons-material";
import { api, ApiError, downloadUrl, post, readToken, setToken } from "./api";
import {
  defaults,
  type Asset,
  type CastDevice,
  type Job,
  type Project,
  type Resolved,
  type Settings as Preferences,
  type StudioState,
} from "./types";
import Player from "./Player";
import { visibleJobs } from "./jobs";
const Editor = lazy(() => import("./Editor"));
const Settings = lazy(() => import("./Settings"));
const Production = lazy(() => import("./Production"));
const Harmony = lazy(() => import("./Harmony"));
const Practice = lazy(() => import("./Practice"));
import { parseRoute, readLocal, rememberSong, songContext, writeLocal, type EditActions, type WorkspaceRoute } from "./workspace";

const navigation = [
  {
    id: "create",
    label: "开始创作",
    short: "创作",
    icon: <AutoAwesomeRounded />,
  },
  {
    id: "library",
    label: "我的资源库",
    short: "资源库",
    icon: <LibraryMusicRounded />,
  },
  { id: "stage", label: "欢唱空间", short: "欢唱", icon: <GraphicEqRounded /> },
  { id: "harmony", label: "和声练习", short: "和声", icon: <AudiotrackRounded /> },
  {
    id: "settings",
    label: "偏好设置",
    short: "设置",
    icon: <SettingsOutlined />,
  },
] as const;
type Page = (typeof navigation)[number]["id"];
const statuses: Record<Job["status"], string> = {
  queued: "等待中",
  running: "处理中",
  review: "已完成",
  completed: "已完成",
  failed: "失败",
  cancelled: "已取消",
};
const emptyState: StudioState = {
  jobs: [],
  library: [],
  settings: defaults,
  capabilities: { bilibili: false, dlna: false },
};

function Jobs({
  jobs,
  openAsset,
  openJob,
  refresh,
}: {
  jobs: Job[];
  openAsset: (id: string) => void;
  openJob?: (job: Job) => void;
  refresh: () => Promise<void>;
}) {
  const [error, setError] = useState("");
  return (
    <section className="panel jobs-panel">
      <div className="section-heading">
        <div>
          <Typography variant="h6">创作任务</Typography>
          <Typography variant="body2" color="text.secondary">
            制作进度和已完成的工程，都在这里。
          </Typography>
        </div>
        <Chip
          size="small"
          label={`${jobs.filter((job) => ["queued", "running"].includes(job.status)).length} 个进行中`}
          variant="outlined"
        />
      </div>
      {error && (
        <Alert severity="error" onClose={() => setError("")}>
          {error}
        </Alert>
      )}
      {!jobs.length ? (
        <div className="task-empty">
          <div className="empty-icon">
            <QueueMusicRounded />
          </div>
          <div>
            <Typography>下一首，由你决定</Typography>
            <Typography variant="body2" color="text.secondary">
              添加一个链接，开始制作你的第一首 KTV。
            </Typography>
          </div>
        </div>
      ) : (
        <div className="job-list">
          {visibleJobs(jobs).map((job) => (
            <div className="job-row" key={job.id}>
              <div className={`job-icon ${job.status}`}>
                {job.status === "running" ? (
                  <EqualizerRounded />
                ) : job.status === "completed" ? (
                  <CheckCircleOutlineRounded />
                ) : (
                  <AudiotrackRounded />
                )}
              </div>
              <div className="job-info">
                <Typography variant="subtitle2">
                  {job.title || "新建创作任务"}
                </Typography>
                <Typography
                  variant="caption"
                  color={job.error ? "error" : "text.secondary"}
                >
                  {job.error || job.stage || statuses[job.status]}
                </Typography>
                {job.status === "running" && (
                  <LinearProgress sx={{ mt: 1, maxWidth: 400, height: 3 }} />
                )}
              </div>
              <Chip
                size="small"
                label={statuses[job.status]}
                color={
                  job.status === "completed"
                    ? "secondary"
                    : job.status === "failed"
                      ? "error"
                      : "default"
                }
                variant="outlined"
              />
              {job.status === "completed" && job.asset_id && ["produce", "preview_mix"].includes(job.operation || "") && <Button component="a" href={downloadUrl(job.asset_id)} download>下载结果</Button>}
              {job.asset_id && (
                <Tooltip
                  title="打开作品"
                >
                  <IconButton
                    aria-label="打开作品"
                    onClick={() => openJob ? openJob(job) : openAsset(job.asset_id!)}
                  >
                    <ArrowForwardRounded />
                  </IconButton>
                </Tooltip>
              )}
              {job.retryable && ["failed", "cancelled"].includes(job.status) && <Button size="small" onClick={async () => {
                try { await post(`/jobs/${job.id}/retry`); await refresh(); }
                catch (cause) { setError((cause as Error).message); }
              }}>重新执行</Button>}
              {["queued", "running"].includes(job.status) && (
                <Tooltip title="取消任务">
                  <IconButton
                    aria-label="取消任务"
                    onClick={async () => {
                      try {
                        await post(`/jobs/${job.id}/cancel`);
                        await refresh();
                      } catch (cause) {
                        setError((cause as Error).message);
                      }
                    }}
                  >
                    <CloseRounded fontSize="small" />
                  </IconButton>
                </Tooltip>
              )}
            </div>
          ))}
        </div>
      )}
    </section>
  );
}

function Create({
  settings,
  capabilities,
  onJob,
  jobs,
  openAsset,
  refresh,
}: {
  settings: Preferences;
  capabilities: StudioState["capabilities"];
  onJob: (job: Job) => void;
  jobs: Job[];
  openAsset: (id: string) => void;
  refresh: () => Promise<void>;
}) {
  const [text, setText] = useState("");
  const [resolved, setResolved] = useState<Resolved>();
  const [page, setPage] = useState(1);
  const [upload, setUpload] = useState<{ id: string; title: string }>();
  const [key, setKey] = useState(settings.default_key);
  const [lyrics, setLyrics] = useState(settings.lyrics_source);
  const [language, setLanguage] = useState(settings.language);
  const [model, setModel] = useState(settings.model);
  const [singerMode, setSingerMode] = useState(settings.singer_mode);
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const [advanced, setAdvanced] = useState(false);
  const file = useRef<HTMLInputElement>(null);
  const run = async (name: string, fn: () => Promise<unknown>) => {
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

  return (
    <div className="create-page page-enter">
      <section className="panel composer">
        <div className="section-heading">
          <div className="heading-icon">
            <span className="icon-tile">
              <AddRounded />
            </span>
            <div>
              <Typography variant="h6">创建 KTV 资源</Typography>
              <Typography variant="body2" color="text.secondary">
                粘贴视频链接，或上传本地音频、视频。
              </Typography>
            </div>
          </div>
          <Chip label="Bilibili" size="small" variant="outlined" />
        </div>
        <div className="source-input">
          <LinkRounded />
          <TextField
            variant="standard"
            fullWidth
            placeholder="粘贴哔哩哔哩视频链接或 BV 号…"
            value={text}
            disabled={!!busy}
            onChange={(event) => {
              setText(event.target.value);
              setResolved(undefined);
              setUpload(undefined);
            }}
            slotProps={{
              input: { disableUnderline: true },
              htmlInput: { "aria-label": "视频链接或 BV 号" },
            }}
            onKeyDown={(event) => {
              if (
                event.key === "Enter" &&
                text.trim() &&
                !busy &&
                capabilities.bilibili
              )
                void run("resolve", async () => {
                  const result = await post<Resolved>("/resolve", { text });
                  setResolved(result);
                  setPage(result.selected_page || result.pages[0]?.page || 1);
                });
            }}
          />
          <Button
            variant="contained"
            disabled={!!busy || !text.trim() || !capabilities.bilibili}
            onClick={() =>
              void run("resolve", async () => {
                const result = await post<Resolved>("/resolve", { text });
                setResolved(result);
                setPage(result.selected_page || result.pages[0]?.page || 1);
              })
            }
          >
            {busy === "resolve" ? "解析中…" : "解析链接"}
            <ArrowForwardRounded sx={{ fontSize: 18, ml: 1 }} />
          </Button>
        </div>
        <Stack
          direction="row"
          spacing={1}
          sx={{ alignItems: "center", mt: 1, mb: 3 }}
        >
          <Button
            size="small"
            color="inherit"
            startIcon={<CloudUploadOutlined />}
            disabled={!!busy}
            onClick={() => file.current?.click()}
          >
            {busy === "upload" ? "素材上传中…" : "上传音频 / 视频"}
          </Button>
          <Typography variant="caption" color="text.secondary">
            MP4 / MKV / WAV / FLAC / MP3
          </Typography>
        </Stack>
        {!capabilities.bilibili && (
          <Alert severity="info" sx={{ mb: 2 }}>
            链接解析尚未就绪，请先完成主机设置。你仍然可以上传本地素材。
          </Alert>
        )}
        <input
          ref={file}
          type="file"
          hidden
          accept="video/*,audio/*,.mkv,.flac,.wav,.mp3,.m4a,.ogg,.opus"
          onChange={(event) => {
            const value = event.target.files?.[0];
            if (value)
              void run("upload", async () => {
                const result = await api<{ id: string; title: string }>(
                  "/uploads",
                  {
                    method: "POST",
                    headers: {
                      "X-Filename": encodeURIComponent(value.name),
                      "Content-Type": "application/octet-stream",
                    },
                    body: value,
                  },
                );
                setUpload(result);
                setResolved(undefined);
                setText("");
              });
            event.target.value = "";
          }}
        />
        {(upload || resolved) && (
          <div className="resolved-source">
            <span className="source-check">
              <CheckCircleOutlineRounded />
            </span>
            <div>
              <Typography variant="subtitle2">
                {upload?.title || resolved?.title}
              </Typography>
              <Typography variant="caption" color="text.secondary">
                {upload
                  ? "本地素材已就绪"
                  : `${resolved?.provider || "Bilibili"} · ${resolved?.pages.length || 1} 个分 P`}
              </Typography>
            </div>
            {resolved && resolved.pages.length > 1 && (
              <TextField
                select
                size="small"
                value={page}
                label="选择分 P"
                onChange={(event) => setPage(Number(event.target.value))}
                sx={{ ml: "auto", minWidth: 170 }}
              >
                {resolved.pages.map((item) => (
                  <MenuItem value={item.page} key={item.page}>
                    {item.page}. {item.part}
                  </MenuItem>
                ))}
              </TextField>
            )}
          </div>
        )}
        <div className="option-grid creator-options">
          <TextField
            select
            label="歌词方式"
            size="small"
            value={lyrics}
            onChange={(event) => setLyrics(event.target.value as typeof lyrics)}
          >
            <MenuItem value="online">在线搜索歌词</MenuItem>
            <MenuItem value="transcribe">本地识别与对齐</MenuItem>
            <MenuItem value="import">导入自己的歌词</MenuItem>
            <MenuItem value="none">暂不添加歌词</MenuItem>
          </TextField>
          <TextField
            select
            label="升降调"
            size="small"
            value={key}
            onChange={(event) => setKey(Number(event.target.value))}
          >
            {Array.from({ length: 25 }, (_, index) => index - 12).map(
              (value) => (
                <MenuItem key={value} value={value}>
                  {value === 0
                    ? "原调"
                    : `${value > 0 ? "+" : ""}${value} 半音`}
                </MenuItem>
              ),
            )}
          </TextField>
        </div>
        {settings.default_mode === "none" && <Typography variant="caption" color="text.secondary" sx={{ display: "block", mt: 1 }}>
          当前按偏好设置仅保留原声；如需自动准备伴奏，可在偏好设置中调整。
        </Typography>}
        {advanced && (
          <div className="option-grid" style={{ marginTop: 18 }}>
            <TextField
              select
              size="small"
              label="歌词语言"
              value={language}
              onChange={(event) =>
                setLanguage(event.target.value as typeof language)
              }
            >
              {[
                ["auto", "自动识别"],
                ["zh", "中文"],
                ["ja", "日语"],
                ["en", "英语"],
                ["ko", "韩语"],
                ["fr", "法语"],
                ["es", "西班牙语"],
                ["de", "德语"],
                ["ru", "俄语"],
                ["it", "意大利语"],
                ["pt", "葡萄牙语"],
                ["th", "泰语"],
              ].map(([value, label]) => (
                <MenuItem key={value} value={value}>
                  {label}
                </MenuItem>
              ))}
            </TextField>
            <TextField
              select
              size="small"
              label="识别模型"
              value={lyrics === "online" ? "online" : model}
              onChange={(event) => {
                if (event.target.value === "online") setLyrics("online");
                else { setModel(event.target.value as typeof model); setLyrics("transcribe"); }
              }}
            >
              <MenuItem value="online">使用在线模型搜索</MenuItem>
              <MenuItem value="turbo">Turbo · 均衡</MenuItem>
              <MenuItem value="small">Small · 轻量</MenuItem>
              <MenuItem value="large-v3">Large v3 · 精度优先</MenuItem>
            </TextField>
            <TextField select size="small" label="演唱者识别" value={singerMode}
              helperText="本地识别时自动分辨男女声；在线歌词可在对齐后识别。多人音色聚类仍属实验。"
              onChange={(event) => setSingerMode(event.target.value as typeof singerMode)}>
              <MenuItem value="gender">自动区分男声 / 女声</MenuItem>
              <MenuItem value="voices">区分同类多名演唱者 · 实验</MenuItem>
              <MenuItem value="off">暂不识别</MenuItem>
            </TextField>
          </div>
        )}
        {error && (
          <Alert severity="error" sx={{ mt: 2 }} onClose={() => setError("")}>
            {error}
          </Alert>
        )}
        <div className="composer-footer">
          <Button
            color="inherit"
            size="small"
            startIcon={<MoreHorizRounded />}
            onClick={() => setAdvanced(!advanced)}
          >
            {advanced ? "收起选项" : "更多选项"}
          </Button>
          <Button
            variant="contained"
            size="large"
            startIcon={
              busy === "create" ? (
                <CircularProgress size={18} color="inherit" />
              ) : (
                <AutoAwesomeRounded />
              )
            }
            disabled={!!busy || (!resolved && !upload)}
            onClick={() =>
              void run("create", async () => {
                const job = await post<Job>("/jobs", {
                  link: resolved?.link || "",
                  page,
                  mode: settings.default_mode === "none" ? "none" : "all",
                  key,
                  lyrics_source: lyrics,
                  language,
                  model,
                  singer_mode: singerMode,
                  ...(upload ? { upload_id: upload.id } : {}),
                });
                onJob(job);
                setResolved(undefined);
                setUpload(undefined);
                setText("");
              })
            }
          >
            生成 KTV 资源
          </Button>
        </div>
      </section>
      <Jobs jobs={jobs} openAsset={openAsset} refresh={refresh} />
    </div>
  );
}

function Library({
  assets,
  onEdit,
  onProduce,
  onHarmony,
  onPlay,
  onQueue,
  onCreate,
  refresh,
}: {
  assets: Asset[];
  onEdit: (asset: Asset) => void;
  onProduce: (asset: Asset) => void;
  onHarmony: (asset: Asset) => void;
  onPlay: (asset: Asset) => void;
  onQueue: (asset: Asset) => void;
  onCreate: () => void;
  refresh: () => Promise<void>;
}) {
  const [query, setQuery] = useState("");
  const [statusFilter, setStatusFilter] = useState("all");
  const [path, setPath] = useState("");
  const [importOpen, setImportOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const filtered = [...assets].sort((a, b) => (songContext(b.id).openedAt || 0) - (songContext(a.id).openedAt || 0)).filter((asset) =>
    asset.title.toLocaleLowerCase().includes(query.toLocaleLowerCase()) && (statusFilter === "all" || statusFilter === "project" && asset.kind === "project" || !!asset.readiness?.includes(statusFilter)),
  );
  return (
    <div className="library-page page-enter">
      {message && (
        <Alert severity="info" sx={{ mb: 2 }} onClose={() => setMessage("")}>
          {message}
        </Alert>
      )}
      <div className="section-heading">
        <div>
          <Typography variant="h4">你的私人曲库</Typography>
          <Typography color="text.secondary">
            {assets.length} 个作品 · 让喜欢的音乐随时待命
          </Typography>
        </div>
        <Stack direction="row" sx={{ gap: 1 }}>
          <Button onClick={() => setImportOpen(true)}>导入工程</Button>
          <Button
            variant="contained"
            startIcon={<AddRounded />}
            onClick={onCreate}
          >
            新建创作
          </Button>
        </Stack>
      </div>
      <TextField
        className="library-search"
        size="small"
        placeholder="搜索你的作品…"
        value={query}
        onChange={(event) => setQuery(event.target.value)}
        slotProps={{
          input: {
            startAdornment: (
              <SearchRounded sx={{ mr: 1, color: "text.secondary" }} />
            ),
          },
          htmlInput: { "aria-label": "搜索资源库" },
        }}
      />
      <Stack direction="row" sx={{ gap: 1, flexWrap: "wrap", my: 2 }}>{[["all", "全部"], ["project", "可编辑"], ["可播放", "可播放"], ["待对齐", "待对齐"], ["待复核", "待复核"], ["输出过期", "输出过期"]].map(([id, label]) => <Button key={id} size="small" variant={statusFilter === id ? "contained" : "outlined"} onClick={() => setStatusFilter(id)}>{label}</Button>)}{(query || statusFilter !== "all") && <Button onClick={() => { setQuery(""); setStatusFilter("all"); }}>清空筛选</Button>}</Stack>
      {!filtered.length ? (
        <div className="panel empty-state">
          <div className="empty-illustration">
            <LibraryMusicRounded />
          </div>
          <Typography variant="h5">
            {query ? "没有找到这首歌" : "把喜欢的音乐，留在这里"}
          </Typography>
          <Typography color="text.secondary">
            {query
              ? "换个关键词试试。"
              : "完成的伴奏与歌词工程会自动加入资源库。"}
          </Typography>
          {!query && (
            <Button
              startIcon={<AddRounded />}
              variant="contained"
              onClick={onCreate}
            >
              创建第一首 KTV
            </Button>
          )}
        </div>
      ) : (
        <div className="asset-grid">
          {filtered.map((asset, index) => (
            <article className="asset-card" key={asset.id}>
              <div className={`asset-cover cover-${index % 4}`}>
                <div className="cover-lines" />
                <GraphicEqRounded className="cover-symbol" />
                <Chip
                  size="small"
                  label={asset.kind === "project" ? "制作工程" : asset.kind === "bundle" ? "工程 / 分轨包" : asset.kind === "audio" ? "无损音频" : "KTV 成片"}
                />
                <button
                  className="cover-play"
                  aria-label={`播放 ${asset.title}`}
                  onClick={() => asset.kind === "bundle" ? (window.location.href = downloadUrl(asset.id)) : onPlay(asset)}
                >
                  <PlayArrowRounded />
                </button>
              </div>
              <div className="asset-content">
                <Typography variant="subtitle1" title={asset.title}>
                  {asset.title}
                </Typography>
                <Typography variant="caption" color="text.secondary">
                  {new Date(asset.created_at * 1000).toLocaleDateString(
                    "zh-CN",
                  )}{" "}
                  ·{" "}
                  {asset.kind === "project" ? "分轨 · 歌词 · 混音" : asset.kind === "bundle" ? "下载后在制作软件中打开" : "可播放与输出"}
                </Typography>
                <Stack direction="row" sx={{ gap: .5, flexWrap: "wrap", my: 1 }}>{asset.readiness?.map(label => <Chip key={label} size="small" label={label} />)}</Stack>
                <div className="asset-actions">
                  {asset.kind === "project" && <Button size="small" variant="contained" onClick={() => onPlay(asset)}>练这首</Button>}
                  {asset.kind === "project" ? (
                    <Button
                      size="small"
                      startIcon={<EditNoteRounded />}
                      onClick={() => onEdit(asset)}
                    >
                      编辑歌词
                    </Button>
                  ) : asset.kind !== "bundle" ? (
                    <Button
                      size="small"
                      startIcon={<PlayArrowRounded />}
                      onClick={() => onPlay(asset)}
                    >
                      开始欢唱
                    </Button>
                  ) : null}
                  {asset.kind === "project" && <Button size="small" onClick={() => onProduce(asset)}>混音 / 导出</Button>}
                  {asset.kind !== "bundle" && <Button size="small" onClick={() => onHarmony(asset)}>分析和声</Button>}
                  {asset.kind !== "project" && (
                    <Tooltip title="下载作品">
                      <IconButton
                        component="a"
                        href={downloadUrl(asset.id)}
                        download
                        aria-label={`下载 ${asset.title}`}
                      >
                        <DownloadRounded />
                      </IconButton>
                    </Tooltip>
                  )}
                  {asset.kind !== "bundle" && <Tooltip title="加入点歌队列">
                    <IconButton
                      aria-label={`将 ${asset.title} 加入队列`}
                      onClick={() => onQueue(asset)}
                    >
                      <PlaylistAddRounded />
                    </IconButton>
                  </Tooltip>}
                </div>
              </div>
            </article>
          ))}
        </div>
      )}
      <Dialog
        open={importOpen}
        onClose={() => !busy && setImportOpen(false)}
        fullWidth
        maxWidth="sm"
      >
        <DialogTitle>导入工程或成品</DialogTitle>
        <DialogContent>
          <Typography variant="body2" color="text.secondary" sx={{ mb: 2 }}>
            填写工作室主机上的工程 ZIP、JSON 或成品 MP4 路径。工程 ZIP 包含所需媒体；JSON 引用的视频和音频需保持原位置。
          </Typography>
          <TextField
            fullWidth
            autoFocus
            label="文件完整路径"
            value={path}
            onChange={(event) => setPath(event.target.value)}
          />
          {error && (
            <Alert severity="error" sx={{ mt: 2 }}>
              {error}
            </Alert>
          )}
        </DialogContent>
        <DialogActions>
          <Button disabled={busy} onClick={() => setImportOpen(false)}>
            取消
          </Button>
          <Button
            disabled={busy || !path.trim()}
            onClick={async () => {
              setBusy(true);
              setError("");
              try {
                await post("/assets/import", { path });
                await refresh();
                setImportOpen(false);
                setPath("");
                setMessage(
                  "工程导入已加入任务，预览准备完成后会出现在资源库。可在开始创作页查看进度。",
                );
              } catch (cause) {
                setError((cause as Error).message);
              } finally {
                setBusy(false);
              }
            }}
          >
            导入
          </Button>
        </DialogActions>
      </Dialog>
    </div>
  );
}

function CastPanel({ asset }: { asset?: Asset }) {
  const [devices, setDevices] = useState<CastDevice[]>([]);
  const [selected, setSelected] = useState("");
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");
  const [error, setError] = useState("");
  const run = async (fn: () => Promise<unknown>) => {
    setBusy(true);
    setError("");
    setMessage("");
    try {
      await fn();
    } catch (cause) {
      setError((cause as Error).message);
    } finally {
      setBusy(false);
    }
  };
  return (
    <section className="panel cast-panel">
      <div className="section-heading">
        <div className="heading-icon">
          <CastConnectedRounded color="secondary" />
          <Typography variant="h6">连接大屏</Typography>
        </div>
        <Chip size="small" variant="outlined" label="DLNA" />
      </div>
      <Typography variant="body2" color="text.secondary">
        由运行 BiliKTV 的电脑搜索同一局域网中的 DLNA 设备，播放已导出的 MP4。
      </Typography>
      <Stack spacing={1.5} sx={{ mt: 2 }}>
        <details>
          <summary>KTV 扫码投屏连接指引</summary>
          <Typography component="div" variant="body2" color="text.secondary" sx={{ mt: 1 }}>
            <ol style={{ paddingLeft: 20, margin: 0 }}>
              <li>按包厢屏幕提示，在指定手机应用中扫码并完成连接。</li>
              <li>让运行 BiliKTV 的电脑也接入包厢允许的投屏网络，再搜索设备。</li>
              <li>核对设备名称与包厢后，选择设备并投屏成片。</li>
            </ol>
            <p style={{ marginBottom: 0 }}>
              包厢须开放标准 DLNA 接收。仅手机连上 Wi-Fi，无法让异地电脑发现设备。
              若包厢要求专用应用或投屏码，可下载成片后按该应用支持的方式投屏。
              扫码连接是否兼容本面板，需在具体门店验证。
            </p>
          </Typography>
        </details>
        <Button
          variant="outlined"
          disabled={busy}
          onClick={() =>
            void run(async () => {
              setDevices([]);
              setSelected("");
              const result = await api<{ devices: CastDevice[] }>(
                "/cast/devices",
              );
              setDevices(result.devices);
              setMessage(
                result.devices.length
                  ? `发现 ${result.devices.length} 台设备，请选择当前包厢或大屏。`
                  : "未发现 DLNA 设备。请确认电脑和接收端在同一投屏网络，接收端已开启 DLNA；访客网络隔离、防火墙或 VPN 也可能影响发现。",
              );
            })
          }
        >
          {busy ? "正在处理…" : "发现投屏设备"}
        </Button>
        {devices.length > 0 && (
          <TextField
            select
            size="small"
            label="接收设备"
            value={selected}
            helperText="请核对包厢或大屏名称后再投屏。"
            onChange={(event) => setSelected(event.target.value)}
          >
            {devices.map((device) => (
              <MenuItem key={device.id} value={device.id}>
                {device.name}{device.address ? ` · ${device.address}` : ""}
              </MenuItem>
            ))}
          </TextField>
        )}
        <Button
          variant="contained"
          startIcon={<CastRounded />}
          disabled={busy || !selected || !asset || asset.kind !== "video"}
          onClick={() =>
            void run(async () => {
              await post("/cast", { asset_id: asset!.id, device_id: selected });
              setMessage("播放请求已发送，可使用下方按钮遥控。");
            })
          }
        >
          {asset?.kind === "project" ? "导出成片后即可投屏" : "投屏当前歌曲"}
        </Button>
        {selected && (
          <Stack direction="row" spacing={2} sx={{ justifyContent: "center" }}>
            {[
              ["play", "播放", <PlayArrowRounded />],
              ["pause", "暂停", <PauseRounded />],
              ["stop", "停止", <StopRounded />],
            ].map(([action, label, icon]) => (
              <Tooltip title={String(label)} key={String(action)}>
                <span>
                  <IconButton
                    aria-label={`投屏${label}`}
                    disabled={busy}
                    onClick={() =>
                      void run(async () => {
                        await post("/cast/control", {
                          device_id: selected,
                          action,
                        });
                        setMessage(`已发送${label}指令`);
                      })
                    }
                  >
                    {icon}
                  </IconButton>
                </span>
              </Tooltip>
            ))}
          </Stack>
        )}
        {error && <Alert severity="error">{error}</Alert>}
        {message && <Alert severity="info">{message}</Alert>}
      </Stack>
    </section>
  );
}

function Stage({
  assets,
  queue,
  setQueue,
  currentId,
  setCurrentId,
  settings,
  goLibrary,
  suspended,
  keyboardEnabled,
}: {
  assets: Asset[];
  queue: string[];
  setQueue: (ids: string[]) => void;
  currentId: string;
  setCurrentId: (id: string) => void;
  settings: Preferences;
  goLibrary: () => void;
  suspended?: boolean;
  keyboardEnabled?: boolean;
}) {
  const current = assets.find((asset) => asset.id === currentId);
  const [project, setProject] = useState<Project | null>(null);
  const [autoPlayId, setAutoPlayId] = useState("");
  useEffect(() => { if (suspended) setAutoPlayId(""); }, [suspended]);
  const [error, setError] = useState("");
  const loadedId = useRef("");
  useEffect(() => {
    if (suspended) return;
    let active = true;
    if (loadedId.current !== current?.id) setProject(null);
    loadedId.current = current?.id || "";
    setError("");
    if (current?.kind === "project")
      api<Project>(`/assets/${current.id}/project`)
        .then((value) => {
          if (active) setProject(value);
        })
        .catch((cause) => {
          if (active) setError(cause.message);
        });
    return () => {
      active = false;
    };
  }, [current?.id, suspended]);
  const next = () => {
    const index = queue.indexOf(currentId);
    if (index + 1 < queue.length) { setAutoPlayId(queue[index + 1]); setCurrentId(queue[index + 1]); }
  };
  return (
    <div className="stage-page page-enter">
      <div className="section-heading">
        <div>
          <Typography variant="h4">今晚，这里是你的舞台</Typography>
          <Typography color="text.secondary">
            选一首歌，调好音量，尽情开唱。
          </Typography>
        </div>
        <Button
          startIcon={<PlaylistAddRounded />}
          variant="outlined"
          onClick={goLibrary}
        >
          去点歌
        </Button>
      </div>
      <div className="stage-grid">
        <div>
          <div className="stage-now">
            <span className="eyebrow">NOW PLAYING</span>
            <Typography variant="h5">
              {current?.title || "等待你的第一首歌"}
            </Typography>
          </div>
          {current ? (
            <Player
              key={current.id}
              asset={current}
              project={project}
              settings={settings}
              autoPlay={!suspended && autoPlayId === current.id}
              onEnded={() => {
                if (settings.auto_play_next) next();
              }}
              suspended={suspended}
              keyboardEnabled={keyboardEnabled}
            />
          ) : (
            <div className="empty-stage">
              <div className="stage-mic">
                <GraphicEqRounded />
              </div>
              <Typography variant="h5">好音乐值得一起听</Typography>
              <Typography color="text.secondary">
                从资源库添加歌曲，开始你的私人 KTV。
              </Typography>
              <Button
                variant="contained"
                startIcon={<AddRounded />}
                onClick={goLibrary}
              >
                添加歌曲
              </Button>
            </div>
          )}
          {error && (
            <Alert severity="error" sx={{ mt: 2 }}>
              {error}
            </Alert>
          )}
          <CastPanel asset={current} />
        </div>
        <section className="panel queue-panel">
          <div className="section-heading">
            <Typography variant="h6">已点歌曲</Typography>
            <Chip size="small" label={`${queue.length} 首`} />
          </div>
          {!queue.length && (
            <div className="empty-state small">
              <QueueMusicRounded
                sx={{ fontSize: 40, color: "text.secondary" }}
              />
              <Typography color="text.secondary">
                属于你的歌单，从这里开始。
              </Typography>
            </div>
          )}
          {queue.map((id, index) => {
            const asset = assets.find((item) => item.id === id);
            if (!asset) return null;
            return (
              <div
                className={`queue-row ${id === currentId ? "current" : ""}`}
                key={id}
              >
                <button className="queue-song" onClick={() => setCurrentId(id)}>
                  <span className="queue-number">
                    {id === currentId ? (
                      <EqualizerRounded fontSize="small" />
                    ) : (
                      String(index + 1).padStart(2, "0")
                    )}
                  </span>
                  <span>{asset.title}</span>
                </button>
                <div className="queue-actions">
                  <IconButton
                    size="small"
                    disabled={index === 0}
                    aria-label="向上移动歌曲"
                    onClick={() => {
                      const value = [...queue];
                      [value[index - 1], value[index]] = [
                        value[index],
                        value[index - 1],
                      ];
                      setQueue(value);
                    }}
                  >
                    <ArrowUpwardRounded sx={{ fontSize: 15 }} />
                  </IconButton>
                  <IconButton
                    size="small"
                    disabled={index === queue.length - 1}
                    aria-label="向下移动歌曲"
                    onClick={() => {
                      const value = [...queue];
                      [value[index + 1], value[index]] = [
                        value[index],
                        value[index + 1],
                      ];
                      setQueue(value);
                    }}
                  >
                    <ArrowDownwardRounded sx={{ fontSize: 15 }} />
                  </IconButton>
                  <IconButton
                    size="small"
                    aria-label="从队列移除"
                    onClick={() => {
                      setQueue(queue.filter((item) => item !== id));
                      if (id === currentId)
                        setCurrentId(
                          queue[index + 1] || queue[index - 1] || "",
                        );
                    }}
                  >
                    <CloseRounded sx={{ fontSize: 15 }} />
                  </IconButton>
                </div>
              </div>
            );
          })}
          <Button
            fullWidth
            size="small"
            sx={{ mt: 2 }}
            startIcon={<AddRounded />}
            onClick={goLibrary}
          >
            继续点歌
          </Button>
        </section>
      </div>
    </div>
  );
}

export default function App() {
  const [state, setState] = useState<StudioState>(emptyState);
  const [ready, setReady] = useState(false);
  const [connected, setConnected] = useState(false);
  const [error, setError] = useState("");
  const [page, setPage] = useState<Page>("create");
  const [editing, setEditing] = useState<Asset>();
  const [harmonyId, setHarmonyId] = useState("");
  const [workTab, setWorkTab] = useState<"lyrics" | "mix" | "practice">("lyrics");
  const editActions = useRef<EditActions | undefined>(undefined);
  const onActions = useCallback((actions: EditActions) => { editActions.current = actions; }, []);
  const [pendingNavigation, setPendingNavigation] = useState<(() => void) | undefined>(undefined);
  const [navigationSaving, setNavigationSaving] = useState(false);
  const [navigationError, setNavigationError] = useState("");
  const [jobsOpen, setJobsOpen] = useState(false);
  const initialised = useRef(false);
  const returnRoute = useRef<WorkspaceRoute | undefined>(undefined);
  const route = useRef<WorkspaceRoute>({ page: "create" });
  const [dirty, setDirty] = useState(false);
  const [authOpen, setAuthOpen] = useState(false);
  const [token, setTokenValue] = useState("");
  const [queue, updateQueue] = useState<string[]>(() => {
    try {
      const value = JSON.parse(localStorage.getItem("biliktv-queue") || "[]");
      return Array.isArray(value)
        ? value.filter((id) => typeof id === "string")
        : [];
    } catch {
      return [];
    }
  });
  const [currentId, setCurrentId] = useState("");
  const [notice, setNotice] = useState("");
  const systemDark = useMediaQuery("(prefers-color-scheme: dark)");
  const dark =
    state.settings.theme === "system"
      ? systemDark
      : state.settings.theme === "dark";
  const theme = useMemo(
    () =>
      createTheme({
        palette: {
          mode: dark ? "dark" : "light",
          primary: { main: dark ? "#8fa6af" : "#3b7794" },
          secondary: { main: dark ? "#8da39a" : "#527d71" },
          success: { main: dark ? "#799588" : "#4e7b67" },
          warning: { main: dark ? "#a59271" : "#8f7650" },
          error: { main: dark ? "#b3827b" : "#a9534d" },
          background: {
            default: dark ? "#101719" : "#f6fafc",
            paper: dark ? "#182225" : "#ffffff",
          },
          text: {
            primary: dark ? "#e2eaed" : "#20333c",
            secondary: dark ? "#8e9fa5" : "#6c818b",
          },
          divider: dark ? "#2d3b40" : "#dce7ec",
        },
        shape: { borderRadius: 12 },
        typography: {
          fontFamily:
            '"Segoe UI", "PingFang SC", "Microsoft YaHei", sans-serif',
          h3: {
            fontWeight: 750,
            fontSize: "3.05rem",
            letterSpacing: "-0.045em",
            lineHeight: 1.3,
          },
          h4: {
            fontWeight: 700,
            fontSize: "1.65rem",
            letterSpacing: "-0.025em",
          },
          h5: { fontWeight: 650, fontSize: "1.23rem" },
          h6: { fontWeight: 650, fontSize: "1.06rem" },
          subtitle1: { fontWeight: 600 },
          button: { textTransform: "none", fontWeight: 600 },
          body2: { lineHeight: 1.7 },
        },
        components: {
          MuiButton: {
            defaultProps: { disableElevation: true },
            styleOverrides: {
              root: { borderRadius: 10, paddingInline: 18 },
              contained: ({ ownerState }) =>
                ownerState.color === "primary"
                  ? {
                      background: dark ? "#49626d" : "#3b7794",
                      color: "#fff",
                      "&:hover": { background: "#4d7486" },
                    }
                  : {},
            },
          },
          MuiChip: {
            styleOverrides: { root: { fontSize: 11, fontWeight: 550 } },
          },
          MuiOutlinedInput: { styleOverrides: { root: { fontSize: 14 } } },
          MuiTooltip: { defaultProps: { arrow: true } },
        },
      }),
    [dark],
  );
  const refresh = useCallback(async () => {
    try {
      const value = await api<StudioState>("/state");
      setState({ ...value, settings: { ...defaults, ...value.settings } });
      setConnected(true);
      setError("");
      setReady(true);
      setAuthOpen(false);
    } catch (cause) {
      setConnected(false);
      const problem = cause as ApiError;
      if (problem.status === 401 || problem.status === 403) setAuthOpen(true);
      else setError(problem.message);
    }
  }, []);
  useEffect(() => {
    readToken();
    void refresh();
    const timer = setInterval(() => void refresh(), 3500);
    return () => clearInterval(timer);
  }, [refresh]);
  useEffect(() => {
    document.documentElement.dataset.theme = dark ? "dark" : "light";
    document
      .querySelector('meta[name="theme-color"]')
      ?.setAttribute("content", dark ? "#101719" : "#f6fafc");
  }, [dark]);
  const setQueue = (ids: string[]) => {
    updateQueue(ids);
    try {
      localStorage.setItem("biliktv-queue", JSON.stringify(ids));
    } catch {
      /* Browser storage may be disabled; the current queue remains usable. */
    }
  };
  const applyRoute = (target: WorkspaceRoute, replaceHistory = false) => {
    const asset = target.assetId ? state.library.find(item => item.id === target.assetId) : undefined;
    if (target.assetId && !asset) { setNotice("上次歌曲已不可用，请从曲库选择歌曲。"); target = { page: "library" }; }
    if (target.page === "settings") returnRoute.current = route.current;
    setDirty(false); editActions.current = undefined;
    setPage(target.page); setEditing(target.page === "library" && asset?.kind === "project" ? asset : undefined);
    setWorkTab(target.tab || "lyrics");
    if (target.page === "harmony") setHarmonyId(asset?.id || "");
    if (target.page === "stage" && asset) setCurrentId(asset.id);
    route.current = target;
    const query = new URLSearchParams({ page: target.page, ...(target.assetId ? { song: target.assetId } : {}), ...(target.tab ? { tab: target.tab } : {}) });
    const url = `${window.location.pathname}${window.location.search}#${query}`;
    if (replaceHistory) history.replaceState({ workspace: target }, "", url); else history.pushState({ workspace: target }, "", url);
    if (target.assetId && target.page !== "settings") writeLocal("biliktv-last-workspace", target);
    if (asset) rememberSong(asset.id, { openedAt: Date.now() }, true);
  };
  const navigate = (action: () => void) => {
    if (dirty) { setNavigationError(""); setPendingNavigation(() => action); }
    else action();
  };
  const go = (target: Page, asset?: Asset, tab: "lyrics" | "mix" | "practice" = "lyrics") => {
    if (route.current.page === target && route.current.assetId === asset?.id && (target !== "library" || !asset || route.current.tab === tab)) return;
    navigate(() => applyRoute({ page: target, ...(asset ? { assetId: asset.id, ...(target === "library" ? { tab } : {}) } : {}) }));
  };
  useEffect(() => {
    if (!ready || initialised.current) return;
    initialised.current = true;
    const params = new URLSearchParams(window.location.hash.slice(1));
    const requested = parseRoute({ page: params.get("page"), assetId: params.get("song") || undefined, tab: params.get("tab") || undefined });
    const saved = requested || parseRoute(readLocal("biliktv-last-workspace")) || { page: "create" as const };
    applyRoute(saved, true);
  }, [ready]);
  useEffect(() => {
    const back = (event: PopStateEvent) => {
      const target = parseRoute(event.state?.workspace); if (!target) return;
      if (dirty) {
        history.pushState({ workspace: route.current }, "", `#${new URLSearchParams({ page: route.current.page, ...(route.current.assetId ? { song: route.current.assetId } : {}), ...(route.current.tab ? { tab: route.current.tab } : {}) })}`);
        navigate(() => applyRoute(target, true));
      } else applyRoute(target, true);
    };
    window.addEventListener("popstate", back); return () => window.removeEventListener("popstate", back);
  }, [dirty, state.library]);
  const onJob = (job: Job) => {
    setState((previous) => ({
      ...previous,
      jobs: [job, ...previous.jobs.filter((item) => item.id !== job.id)],
    }));
    void refresh();
  };
  const addQueue = (asset: Asset) => {
    if (!queue.includes(asset.id)) setQueue([...queue, asset.id]);
    setNotice(`已将「${asset.title}」加入点歌队列`);
  };
  const play = (asset: Asset) => {
    if (asset.kind === "project") { go("library", asset, "practice"); return; }
    navigate(() => { addQueue(asset); setCurrentId(asset.id); applyRoute({ page: "stage", assetId: asset.id }); });
  };
  const openAsset = (id: string) => {
    const asset = state.library.find((item) => item.id === id);
    if (asset?.kind === "bundle") go("library");
    else if (asset) asset.kind === "project" ? go("library", asset) : play(asset);
    else void refresh();
  };
  const openJob = (job: Job) => {
    const source = state.library.find(asset => asset.id === (job.source_asset_id || job.asset_id));
    if (source && job.operation?.startsWith("harmony")) go("harmony", source);
    else if (source?.kind === "project") go("library", source, ["produce", "preview_mix", "separate", "stem"].includes(job.operation || "") ? "mix" : "lyrics");
    else if (job.asset_id) openAsset(job.asset_id);
  };
  const running = state.jobs.filter((job) =>
    ["queued", "running"].includes(job.status),
  ).length;

  return (
    <ThemeProvider theme={theme}>
      <CssBaseline />
      <div className="app-shell">
        <aside className="sidebar">
          <a
            className="brand"
            href="#"
            onClick={(event) => {
              event.preventDefault();
              go("create");
            }}
          >
            <span className="brand-icon">
              <GraphicEqRounded />
            </span>
            <span>
              Bili<span className="brand-accent">KTV</span>
              <small>私人音乐工作室</small>
            </span>
          </a>
          <div className="nav-label">工作空间</div>
          <nav aria-label="主导航">
            {navigation.map((item) => (
              <button
                key={item.id}
                className={`nav-item ${page === item.id ? "active" : ""}`}
                onClick={() => go(item.id)}
              >
                {item.icon}
                <span>{item.label}</span>
                {item.id === "stage" && queue.length > 0 && (
                  <span className="nav-count">{queue.length}</span>
                )}
              </button>
            ))}
          </nav>
          <div className="sidebar-note">
            <div className="note-bars">
              <span />
              <span />
              <span />
              <span />
              <span />
            </div>
            <Typography variant="subtitle2">每一首，都有你的声音</Typography>
            <Typography variant="caption" color="text.secondary">
              从创作到开唱，让音乐留在身边。
            </Typography>
          </div>
          <div className="sidebar-footer">
            <span className={`connection-dot ${connected ? "online" : ""}`} />
            <span>{connected ? "工作室已连接" : "正在连接工作室"}</span>
          </div>
        </aside>
        <div className="workspace">
          <header className="topbar">
            <div className="breadcrumb">
              <span>BiliKTV</span>
              <span>/</span>
              <strong>
                {editing
                  ? "制作工作台"
                  : navigation.find((item) => item.id === page)?.label}
              </strong>
            </div>
            <div className="topbar-right">
              {currentId && page !== "stage" && <Chip size="small" icon={<PlayArrowRounded />} label="返回播放" onClick={() => go("stage")} />}
              {(running > 0 || state.jobs.length > 0) && (
                <Chip
                  size="small"
                  icon={<EqualizerRounded />}
                  label={running ? `${running} 个任务进行中` : "查看任务"}
                  onClick={() => setJobsOpen(true)}
                />
              )}
              <Chip
                className="local-chip"
                size="small"
                variant="outlined"
                icon={<RadioButtonCheckedRounded />}
                label="你的私人工作室"
              />
              <button
                className="profile"
                aria-label="打开设置"
                onClick={() => go("settings")}
              >
                <AudiotrackRounded fontSize="small" />
              </button>
            </div>
          </header>
          <main>
            {error && (
              <Alert
                severity="warning"
                sx={{ mb: 3 }}
                action={<Button onClick={() => void refresh()}>重试</Button>}
              >
                {error}
              </Alert>
            )}
            {notice && (
              <Alert
                severity="success"
                sx={{ mb: 2 }}
                onClose={() => setNotice("")}
              >
                {notice}
              </Alert>
            )}
            <Suspense
              fallback={
                <div className="loading">
                  <CircularProgress />
                  <Typography color="text.secondary">
                    正在打开工作台…
                  </Typography>
                </div>
              }
            >
              {ready && <div hidden={page !== "create" || !!editing}><Create settings={state.settings} capabilities={state.capabilities} onJob={onJob} jobs={state.jobs} openAsset={openAsset} refresh={refresh} /></div>}
              {ready && (editing || page === "harmony" && harmonyId || page === "stage" && currentId) && <div className="panel song-workspace-header">
                <Typography variant="h6">{(editing || state.library.find(item => item.id === (page === "harmony" ? harmonyId : currentId)))?.title}</Typography>
                <Stack direction="row" sx={{ gap: 1, flexWrap: "wrap" }}>
                  {([['practice', '练习'], ['lyrics', '歌词'], ['mix', '混音'], ['harmony', '和声']] as const).map(([view, label]) => {
                    const asset = editing || state.library.find(item => item.id === (page === "harmony" ? harmonyId : currentId));
                    return <Button key={view} disabled={!asset || view !== "harmony" && asset.kind !== "project"} variant={(page === "harmony" ? view === "harmony" : !!editing && workTab === view) ? "contained" : "outlined"} onClick={() => { if (asset) go(view === "harmony" ? "harmony" : "library", asset, view === "harmony" ? "lyrics" : view); }}>{label}</Button>;
                  })}
                  <Button onClick={() => go("settings")}>准备模型 / 设置</Button>
                  <Button onClick={() => setJobsOpen(true)}>查看任务</Button>
                </Stack><Typography variant="body2" role="status">{dirty ? "有未提交草稿" : "工程已载入"} · 定位使用原曲秒数 · 返回后暂停</Typography>
              </div>}
              {!ready ? <div className="loading"><CircularProgress /><Typography color="text.secondary">正在连接你的音乐工作室…</Typography></div>
                : editing ? <div>
                  {workTab === "practice" ? <Practice key={editing.id} asset={editing} settings={state.settings} onEdit={() => go("library", editing, "lyrics")} />
                    : workTab === "lyrics" ? <Editor key={editing.id} asset={editing} settings={state.settings} jobs={state.jobs} onBack={() => go("library")} onDirty={setDirty} onJob={onJob} onActions={onActions} />
                    : <Production key={editing.id} asset={editing} settings={state.settings} jobs={state.jobs} onJob={onJob} onDirty={setDirty} onActions={onActions} onBack={() => go("library")} />}
                </div> : page === "create" ? null : page === "library" ? <>
                  {parseRoute(readLocal("biliktv-last-workspace"))?.assetId && <Button sx={{ mb: 2 }} onClick={() => { const saved = parseRoute(readLocal("biliktv-last-workspace")); if (saved) navigate(() => applyRoute(saved)); }}>继续上次歌曲</Button>}
                  <Library assets={state.library} onEdit={asset => go("library", asset)} onProduce={asset => go("library", asset, "mix")} onHarmony={asset => go("harmony", asset)} onPlay={play} onQueue={addQueue} onCreate={() => go("create")} refresh={refresh} />
                </> : page === "stage" ? null : page === "harmony" ? <Harmony key={harmonyId || "all"} assets={state.library} initialAssetId={harmonyId || currentId} jobs={state.jobs} onJob={onJob} onDirty={setDirty} onActions={onActions} onAsset={id => { const asset = state.library.find(item => item.id === id); if (asset) go("harmony", asset); }} onSettings={() => go("settings")} onCreate={() => go("create")} /> : <>
                  {returnRoute.current && <Button sx={{ mb: 2 }} onClick={() => { if (returnRoute.current) navigate(() => applyRoute(returnRoute.current!)); }}>返回歌曲工作区</Button>}
                  <Settings settings={state.settings} onSave={settings => setState(previous => ({ ...previous, settings }))} />
                </>}
              {ready && <div hidden={page !== "stage" || !!editing}>
                <Stage assets={state.library} queue={queue} setQueue={setQueue}
                  currentId={currentId} setCurrentId={setCurrentId} settings={state.settings}
                  goLibrary={() => go("library")} suspended={!!editing || page !== "stage"}
                  keyboardEnabled={page === "stage" && !editing} />
              </div>}
            </Suspense>
            <footer className="page-footer">
              <span>BiliKTV STUDIO</span>
              <span>为每一个热爱唱歌的你</span>
            </footer>
          </main>
        </div>
        <nav className="mobile-nav" aria-label="移动端导航">
          {navigation.map((item) => (
            <button
              key={item.id}
              className={page === item.id ? "active" : ""}
              onClick={() => go(item.id)}
            >
              <Badge
                color="secondary"
                variant="dot"
                invisible={item.id !== "stage" || queue.length === 0}
              >
                {item.icon}
              </Badge>
              <span>{item.short}</span>
            </button>
          ))}
        </nav>
        <Dialog open={!!pendingNavigation} onClose={() => { if (!navigationSaving) setPendingNavigation(undefined); }} aria-labelledby="navigation-draft-title">
          <DialogTitle id="navigation-draft-title">保留当前编辑成果</DialogTitle><DialogContent><Typography>当前歌曲有未提交的修改。保存成功后可以继续切换。</Typography>{navigationError && <Alert severity="error">{navigationError}</Alert>}</DialogContent>
          <DialogActions sx={{ flexWrap: "wrap" }}><Button disabled={navigationSaving} onClick={() => setPendingNavigation(undefined)}>继续编辑</Button><Button disabled={navigationSaving} onClick={() => { editActions.current?.discard(); const action = pendingNavigation; setPendingNavigation(undefined); action?.(); }}>放弃并继续</Button><Button variant="contained" disabled={navigationSaving || !editActions.current} onClick={async () => {
            setNavigationSaving(true); setNavigationError("");
            try { await editActions.current!.save(); const action = pendingNavigation; setPendingNavigation(undefined); action?.(); } catch (cause) { setNavigationError((cause as Error).message); } finally { setNavigationSaving(false); }
          }}>{navigationSaving ? "正在保存…" : "保存并继续"}</Button></DialogActions>
        </Dialog>
        <Dialog open={jobsOpen} onClose={() => setJobsOpen(false)} fullWidth maxWidth="md"><DialogTitle>工作室任务</DialogTitle><DialogContent><Jobs jobs={state.jobs} refresh={refresh} openAsset={id => { setJobsOpen(false); openAsset(id); }} openJob={job => { setJobsOpen(false); openJob(job); }} /></DialogContent><DialogActions><Button onClick={() => setJobsOpen(false)}>返回当前工作</Button></DialogActions></Dialog>
        <Dialog open={authOpen} fullWidth maxWidth="xs">
          <DialogTitle>连接你的工作室</DialogTitle>
          <DialogContent>
            <Typography variant="body2" color="text.secondary" sx={{ mb: 2 }}>
              使用启动器提供的连接链接，或粘贴访问令牌连接这台主机。
            </Typography>
            <TextField
              fullWidth
              autoFocus
              type="password"
              label="访问令牌"
              value={token}
              onChange={(event) => setTokenValue(event.target.value)}
              autoComplete="off"
            />
          </DialogContent>
          <DialogActions>
            <Button
              disabled={!token.trim()}
              onClick={() => {
                setToken(token);
                void refresh();
              }}
            >
              连接
            </Button>
          </DialogActions>
        </Dialog>
      </div>
    </ThemeProvider>
  );
}

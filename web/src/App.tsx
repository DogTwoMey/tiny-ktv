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
  ArrowForwardRounded,
  AudiotrackRounded,
  AutoAwesomeRounded,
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
  PlayArrowRounded,
  PlaylistAddRounded,
  QueueMusicRounded,
  RadioButtonCheckedRounded,
  SearchRounded,
  SettingsOutlined,
} from "@mui/icons-material";
import { api, ApiError, downloadUrl, post, readToken, setToken } from "./api";
import {
  defaults,
  type Asset,
  type Job,
  type Project,
  type Resolved,
  type Settings as Preferences,
  type StudioState,
} from "./types";
import PartyStage from "./PartyStage";
import { newRequestId, type SingingQueue } from "./party";
import { jobDestination, jobTitle, visibleJobs, processingJobs, projectAsset, libraryProjects } from "./jobs";
import RuntimePanel from "./RuntimePanel";
import { blockerLabels, operationBlockers, type Blocker, type Operation, type OperationRequest, type OperationContext, type Preflight } from "./capabilities";
import { normalizeLyricSongTitle } from "./lyricSearch";
import { creationDefaults, isCompleteSource, mergeCreationDefaults } from "./creation";
const Editor = lazy(() => import("./Editor"));
const Settings = lazy(() => import("./Settings"));
const Production = lazy(() => import("./Production"));
const Harmony = lazy(() => import("./Harmony"));
const Practice = lazy(() => import("./Practice"));
import { libraryView, parseRoute, readLocal, readSession, rememberSong, songContext, writeLocal, writeSession, type LibraryView, type WorkspaceTask, type EditActions, type WorkspaceRoute } from "./workspace";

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
  assets = [],
  openAsset,
  openJob,
  refresh,
  history = false,
}: {
  history?: boolean;
  jobs: Job[];
  openAsset: (id: string) => void;
  openJob?: (job: Job) => void;
  assets?: Asset[];
  refresh: () => Promise<void>;
}) {
  const [error, setError] = useState("");
  const displayed = history ? visibleJobs(jobs) : processingJobs(jobs);
  if (!history && !displayed.length) return null;
  return (
    <section className="panel jobs-panel">
      <div className="section-heading">
        <div>
          <Typography variant="h6">{history ? "任务记录" : "正在处理"}</Typography>
          <Typography variant="body2" color="text.secondary">
            {history ? "按工程查看处理记录与结果。" : "完成后可在工程中继续编辑。"}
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
          {displayed.map((job) => (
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
                  {jobTitle(job, assets)}
                </Typography>
                <Typography variant="caption" color="text.secondary" component="p">工程 {(job.project_id || job.source_asset_id || job.asset_id || job.id).slice(0, 8)}</Typography>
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
              {job.status === "completed" && job.asset_id && ["produce", "preview_mix", "export", "import"].includes(job.operation || "") && <Button component="a" href={downloadUrl(job.asset_id)} download>下载结果</Button>}
              {(job.asset_id || job.source_asset_id) && <Button size="small" onClick={() => openJob ? openJob(job) : openAsset(job.asset_id!)}>{jobDestination(job, assets)?.label || "查看作品"}</Button>}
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
  preflight,
  openJob,
  assets,
}: {
  settings: Preferences;
  capabilities: StudioState["capabilities"];
  onJob: (job: Job) => void;
  jobs: Job[];
  openAsset: (id: string) => void;
  refresh: () => Promise<void>;
  preflight: Preflight;
  openJob: (job: Job) => void;
  assets: Asset[];
}) {
  const [text, setText] = useState("");
  const [resolved, setResolved] = useState<Resolved>();
  const [page, setPage] = useState(1);
  const [upload, setUpload] = useState<{ id: string; title: string }>();
  const [options, setOptions] = useState(() => creationDefaults(settings));
  const { mode, lyrics, language, model, singerMode } = options;
  const touched = useRef(new Set<keyof typeof options>());
  const defaultsRef = useRef(creationDefaults(settings));
  defaultsRef.current = creationDefaults(settings);
  const choose = <K extends keyof typeof options>(key: K, value: typeof options[K]) => { touched.current.add(key); setOptions(previous => ({ ...previous, [key]: value })); };
  const setLyrics = (value: typeof lyrics) => choose("lyrics", value);
  const setLanguage = (value: typeof language) => choose("language", value);
  const setModel = (value: typeof model) => choose("model", value);
  const setSingerMode = (value: typeof singerMode) => choose("singerMode", value);
  useEffect(() => { setOptions(previous => mergeCreationDefaults(previous, creationDefaults(settings), touched.current)); }, [settings.default_mode, settings.lyrics_source, settings.language, settings.model, settings.singer_mode]);
  const [lyricsText, setLyricsText] = useState("");
  const lyricFile = useRef<HTMLInputElement>(null);
  const sourceGeneration = useRef(0);
  const resolving = useRef("");
  const resolvedInput = useRef("");
  const parseOnPaste = useRef(false);
  const [lyricsSong, setLyricsSong] = useState("");
  const [lyricsArtist, setLyricsArtist] = useState("");
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const [advanced, setAdvanced] = useState(false);
  const [separationModel, setSeparationModel] = useState("auto");
  const file = useRef<HTMLInputElement>(null);
  const creationIntent = useRef("");
  creationIntent.current = JSON.stringify({ text, resolved, page, upload, options, lyricsText, lyricsSong, lyricsArtist, separationModel });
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
  const resolveSource = (input = text) => {
    if (!input.trim() || resolving.current === input || resolvedInput.current === input) return;
    const generation = ++sourceGeneration.current;
    resolving.current = input;
    setBusy("resolve"); setError("");
    void (async () => {
      try {
        const result = await post<Resolved>("/resolve", { text: input });
        if (generation !== sourceGeneration.current) return;
        resolvedInput.current = input;
        setResolved(result);
        setPage(result.selected_page || result.pages[0]?.page || 1);
        setLyricsSong(result.song || normalizeLyricSongTitle(result.title));
        setLyricsArtist(result.artist || "");
      } catch (cause) { if (generation === sourceGeneration.current) setError((cause as Error).message); }
      finally { if (resolving.current === input) { resolving.current = ""; setBusy(""); } }
    })();
  };
  useEffect(() => {
    if (parseOnPaste.current && isCompleteSource(text) && capabilities.bilibili) { parseOnPaste.current = false; resolveSource(text); }
  }, [text]);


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
            disabled={!!busy && busy !== "resolve"}
            onPaste={() => { parseOnPaste.current = true; }}
            onBlur={() => { if (isCompleteSource(text) && capabilities.bilibili && !busy) resolveSource(); }}
            onChange={(event) => {
              sourceGeneration.current++;
              resolvedInput.current = "";
              setText(event.target.value);
              setResolved(undefined);
              setUpload(undefined);
              setLyricsSong("");
              setLyricsArtist("");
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
                resolveSource();
            }}
          />
          <Button
            variant="contained"
            disabled={!!busy || !text.trim() || !capabilities.bilibili}
            onClick={() => resolveSource()}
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
          <Button disabled={!!busy} onClick={() => void run("example", async () => onJob(await post<Job>("/examples")))}>{busy === "example" ? "正在创建示例…" : "创建离线练习示例"}</Button>
        </Stack>
        <Typography variant="caption" color="text.secondary">示例音视频和歌词由程序合成（CC0），每次创建独立工程；可离线练习、编辑及导出。</Typography>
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
                setLyricsSong(normalizeLyricSongTitle(result.title));
                setLyricsArtist("");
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
          <TextField select size="small" label="本次音轨准备" value={mode} onChange={event => choose("mode", event.target.value as typeof mode)}><MenuItem value="none">仅保留原声</MenuItem><MenuItem value="all">准备伴奏与人声</MenuItem></TextField>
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
        </div>
        {lyrics === "import" && <Stack spacing={1} sx={{ mt: 2 }}>
          <TextField label="自己的歌词 TXT / LRC" multiline minRows={4} value={lyricsText} onChange={event => setLyricsText(event.target.value)} slotProps={{ htmlInput: { maxLength: 10000 } }} helperText="LRC 保留行时间；TXT 创建后可对齐与校准。" />
          <Button onClick={() => lyricFile.current?.click()}>选择歌词文件</Button>
          <input ref={lyricFile} hidden type="file" accept=".txt,.lrc" onChange={event => { const selected = event.target.files?.[0]; event.target.value = ""; if (selected) void run("lyrics-file", async () => { if (selected.size > 128000) throw new Error("歌词文件过大"); const value = await selected.text(); if (value.length > 10000) throw new Error("整首歌词最多 10000 字"); setLyricsText(value.replace(/^\uFEFF/, "")); }); }} />
        </Stack>}
        {lyrics === "online" && (
          <div className="option-grid" style={{ marginTop: 18 }}>
            <TextField size="small" label="搜索歌名" value={lyricsSong} onChange={event => setLyricsSong(event.target.value)}
              slotProps={{ htmlInput: { maxLength: 200 } }} helperText="根据视频标题、简介预填，可手动修改" />
            <TextField size="small" label="搜索歌手（可选）" value={lyricsArtist} onChange={event => setLyricsArtist(event.target.value)}
              slotProps={{ htmlInput: { maxLength: 100 } }} />
          </div>
        )}
        {mode === "none" && <Typography variant="caption" color="text.secondary" sx={{ display: "block", mt: 1 }}>
          本次保留原声，之后可按需要准备伴奏和人声音轨。
        </Typography>}
        {advanced && (
          <div className="option-grid" style={{ marginTop: 18 }}>
            <TextField select size="small" label="分离模型" value={separationModel} disabled={mode === "none" && lyrics !== "transcribe"}
              onChange={event => { setSeparationModel(event.target.value); if (event.target.value === "vocal") setSingerMode("off"); else if (event.target.value === "gender" && singerMode === "off") setSingerMode("gender"); }}>
              <MenuItem value="auto">按演唱者设置选择</MenuItem><MenuItem value="vocal">UVR MDX · 伴奏 / 人声</MenuItem><MenuItem value="gender">BS-Roformer · 男声 / 女声</MenuItem>
              <MenuItem value="unmixx" disabled>UNMIXX · 推理待接入</MenuItem><MenuItem value="medleyvox" disabled>MedleyVox · 推理待接入</MenuItem>
            </TextField>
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
            {lyrics === "transcribe" && <TextField
              select
              size="small"
              label="识别模型"
              value={model}
              onChange={(event) => {
                setModel(event.target.value as typeof model);
              }}
            >
              <MenuItem value="turbo">Turbo · 均衡</MenuItem>
              <MenuItem value="small">Small · 轻量</MenuItem>
              <MenuItem value="large-v3">Large v3 · 精度优先</MenuItem>
            </TextField>}
            <TextField select size="small" label="演唱者识别" value={singerMode}
              helperText="先区分男声和女声；选择多人时，工程生成后异步分析同一性别内的角色。在线歌词有可用模型时自动对齐。"
              onChange={(event) => { setSingerMode(event.target.value as typeof singerMode); if (event.target.value !== "off" && separationModel === "vocal") setSeparationModel("auto"); }}>
              <MenuItem value="gender">自动区分男声 / 女声</MenuItem>
              <MenuItem value="voices">区分同类多名演唱者 · 实验</MenuItem>
              <MenuItem value="off">暂不识别</MenuItem>
            </TextField>
          </div>
        )}
        {!advanced && <Typography variant="caption">{language === "auto" ? "自动识别语言" : language} · {lyrics === "transcribe" ? model : lyrics === "online" ? "在线歌词" : lyrics === "import" ? "自己的歌词" : "暂不添加歌词"} · {singerMode === "off" ? "暂不识别演唱者" : singerMode === "voices" ? "多人演唱者" : "男声 / 女声"}</Typography>}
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
            disabled={!!busy || (!resolved && !upload) || (lyrics === "online" && !lyricsSong.trim()) || (lyrics === "import" && !lyricsText.trim())}
            onClick={() =>
              void run("create", async () => {
                const requirements: OperationRequest[] = [];
                if (mode !== "none" || lyrics === "transcribe") requirements.push({ id: "separate", model_id: separationModel !== "auto" ? separationModel : singerMode === "off" || lyrics === "none" ? "vocal" : "gender" });
                if (lyrics === "transcribe") requirements.push({ id: "transcribe", model_id: model });
                const intent = creationIntent.current;
                if (!await preflight(requirements, { label: "生成 KTV 资源", isCurrent: () => creationIntent.current === intent })) return;
                const job = await post<Job>("/jobs", {
                  link: resolved?.link || "",
                  page,
                  mode,
                  lyrics_source: lyrics,
                  ...(lyrics === "import" ? { lyrics_text: lyricsText, lyrics_format: /\[\d+:\d/.test(lyricsText) ? "lrc" : "txt" } : {}),
                  ...(resolved ? { resolved_title: resolved.title.slice(0, 200) } : {}),
                  ...(lyrics === "online" ? { lyrics_song: lyricsSong.trim(), lyrics_artist: lyricsArtist.trim() } : {}),
                  language,
                  model,
                  singer_mode: singerMode,
                  ...(separationModel !== "auto" ? { separation_model: separationModel } : {}),
                  ...(upload ? { upload_id: upload.id } : {}),
                });
                onJob(job);
                touched.current.clear(); setOptions(defaultsRef.current); setLyricsText("");
                setSeparationModel("auto");
                resolvedInput.current = "";
                setResolved(undefined);
                setUpload(undefined);
                setText("");
                setLyricsSong("");
                setLyricsArtist("");
              })
            }
          >
            生成 KTV 资源
          </Button>
        </div>
      </section>
      <Jobs jobs={jobs} assets={assets} openAsset={openAsset} openJob={openJob} refresh={refresh} />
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
  view,
  onView,
  onJob,
  jobs,
  openJob,
  onTask,
}: {
  assets: Asset[];
  onEdit: (asset: Asset) => void;
  onProduce: (asset: Asset) => void;
  onHarmony: (asset: Asset) => void;
  onPlay: (asset: Asset) => void;
  onQueue: (asset: Asset) => void;
  onCreate: () => void;
  refresh: () => Promise<void>;
  view: LibraryView; onView: (view: LibraryView) => void;
  onJob: (job: Job) => void; jobs: Job[]; openJob: (job: Job) => void;
  onTask: (asset: Asset, task: WorkspaceTask) => void;
}) {
  const query = view.query, statusFilter = view.filter;
  const setQuery = (query: string) => onView({ ...view, query, anchor: undefined, scroll: 0 });
  const setStatusFilter = (filter: string) => onView({ ...view, filter, anchor: undefined, scroll: 0 });
  const importFile = useRef<HTMLInputElement>(null);
  useEffect(() => {
    const frame = requestAnimationFrame(() => {
      const anchor = view.anchor && document.getElementById(`asset-${view.anchor}`);
      if (anchor) { anchor.scrollIntoView({ block: "center" }); anchor.querySelector<HTMLElement>("button")?.focus({ preventScroll: true }); }
      else window.scrollTo(0, view.scroll);
    });
    return () => cancelAnimationFrame(frame);
  }, []);
  const leave = (asset: Asset, action: (asset: Asset) => void) => { onView({ ...view, anchor: asset.id, scroll: window.scrollY }); action(asset); };
  const [path, setPath] = useState("");
  const [importOpen, setImportOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const projects = libraryProjects(assets);
  const filtered = [...projects].sort((a, b) => (songContext(b.id).openedAt || 0) - (songContext(a.id).openedAt || 0)).filter((asset) =>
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
            {projects.length} 个工程 · 让喜欢的音乐随时待命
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
            {query || statusFilter !== "all" ? "没有符合条件的作品" : "把喜欢的音乐，留在这里"}
          </Typography>
          <Typography color="text.secondary">
            {query
              ? "换个关键词试试。"
              : "完成的伴奏与歌词工程会自动加入资源库。"}
          </Typography>
          {!query && statusFilter === "all" && (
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
            <article className="asset-card" key={asset.id} id={`asset-${asset.id}`}>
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
                  onClick={() => asset.kind === "bundle" ? (window.location.href = downloadUrl(asset.id)) : leave(asset, onPlay)}
                >
                  <PlayArrowRounded />
                </button>
              </div>
              <div className="asset-content">
                <Button className="asset-title" title={asset.title} onClick={() => asset.kind === "bundle" ? (window.location.href = downloadUrl(asset.id)) : leave(asset, onEdit)}>{asset.title}</Button>
                <Typography variant="caption" color="text.secondary" component="p">工程 {asset.id.slice(0, 8)}</Typography>
                <Typography variant="caption" color="text.secondary">
                  {new Date(asset.created_at * 1000).toLocaleDateString(
                    "zh-CN",
                  )}{" "}
                  ·{" "}
                  {asset.kind === "project" ? "分轨 · 歌词 · 混音" : asset.kind === "bundle" ? "下载后在制作软件中打开" : "可播放与输出"}
                </Typography>
                <Stack direction="row" sx={{ gap: .5, flexWrap: "wrap", my: 1 }}>{asset.readiness?.map(label => <Chip key={label} size="small" label={label} />)}{asset.kind === "project" && Object.entries(asset.todo || {}).filter(([, count]) => count > 0).map(([task, count]) => <Button key={task} size="small" onClick={() => leave(asset, item => onTask(item, task as WorkspaceTask))}>{({ import: "添加歌词", align: "待对齐", "lyrics-review": "复核歌词", "harmony-review": "复核和声", output: "更新输出" } as Record<string, string>)[task]} {count}</Button>)}</Stack>
                <div className="asset-actions">
                  {asset.kind === "project" && <Button size="small" variant="contained" onClick={() => leave(asset, onPlay)}>练这首</Button>}
                  {asset.kind === "project" ? (
                    <Button
                      size="small"
                      startIcon={<EditNoteRounded />}
                      onClick={() => leave(asset, onEdit)}
                    >
                      打开工程
                    </Button>
                  ) : asset.kind !== "bundle" ? (
                    <Button
                      size="small"
                      startIcon={<PlayArrowRounded />}
                      onClick={() => leave(asset, onPlay)}
                    >
                      开始欢唱
                    </Button>
                  ) : null}
                  {asset.kind === "project" && <Button size="small" onClick={() => leave(asset, onProduce)}>混音 / 导出</Button>}
                  {asset.kind === "video" && <Button size="small" onClick={() => leave(asset, onEdit)}>编辑歌词 / 混音</Button>}
                  {asset.kind !== "bundle" && <Button size="small" onClick={() => leave(asset, onHarmony)}>分析和声</Button>}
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
                {processingJobs(jobs).filter(job => (job.project_id || job.source_asset_id || job.asset_id) === asset.id || job.operation === "workspace" && job.source_asset_id === asset.id).map(job => <Alert key={job.id} severity="info" sx={{ mt: 1 }} action={<Button size="small" onClick={() => openJob(job)}>打开</Button>}>{job.stage || "等待处理"}</Alert>)}
                {asset.kind === "project" && assets.some(item => item.id !== asset.id && projectAsset(item, assets).id === asset.id) && <details className="project-outputs">
                  <summary>工程输出（{assets.filter(item => item.id !== asset.id && projectAsset(item, assets).id === asset.id).length}）</summary>
                  {assets.filter(item => item.id !== asset.id && projectAsset(item, assets).id === asset.id).map(output => <div key={output.id} className="project-output-row">
                    <Typography variant="caption">{({ video: "KTV 成片", audio: "音频", bundle: "工程包", project: "工程" })[output.kind]} · {new Date(output.created_at * 1000).toLocaleDateString("zh-CN")}</Typography>
                    {output.kind !== "bundle" && <Button size="small" onClick={() => leave(output, onPlay)}>播放</Button>}
                    <Button size="small" component="a" href={downloadUrl(output.id)} download>下载</Button>
                    <Button size="small" onClick={() => leave(asset, onEdit)}>编辑工程</Button>
                  </div>)}
                </details>}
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
            选择完整工程 ZIP，上传后即可在这台工作室继续编辑。主机路径方式适用于处理主机上的 JSON 或 MP4。
          </Typography>
          <Button variant="contained" disabled={busy} onClick={() => importFile.current?.click()}>选择工程 ZIP</Button>
          <input ref={importFile} type="file" hidden accept=".zip" onChange={event => { const selected = event.target.files?.[0]; event.target.value = ""; if (!selected) return; setBusy(true); setError(""); void (async () => { try { const uploaded = await api<{ id: string }>("/uploads/project", { method: "POST", headers: { "X-Filename": encodeURIComponent(selected.name), "Content-Type": "application/octet-stream" }, body: selected }); const job = await post<Job>("/assets/import-upload", { upload_id: uploaded.id }); onJob(job); setImportOpen(false); setMessage("工程包已上传，正在准备预览。"); } catch (cause) { setError((cause as Error).message); } finally { setBusy(false); } })(); }} />
          <details><summary>处理主机文件路径</summary><TextField
            fullWidth
            label="文件完整路径"
            value={path}
            onChange={(event) => setPath(event.target.value)}
          /></details>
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
                onJob(await post<Job>("/assets/import", { path }));
                await refresh();
                setImportOpen(false);
                setPath("");
                setMessage(
                  "工程导入已加入任务，完成后可从下方任务直接打开。",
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
  const [libraryState, setLibraryState] = useState(() => libraryView(readSession("biliktv-library-view")));
  const onLibraryView = (value: LibraryView) => { setLibraryState(value); writeSession("biliktv-library-view", value); };
  const [workspaceTask, setWorkspaceTask] = useState<WorkspaceTask>();
  const practiceReturn = useRef<WorkspaceRoute | undefined>(undefined);
  const [completion, setCompletion] = useState<Job>();
  const seenJobs = useRef<Map<string, string> | undefined>(undefined);
  const [autoPlayEntry, setAutoPlayEntry] = useState("");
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
  const openingWorkspace = useRef(false);
  const pendingWorkspace = useRef<{ jobId: string; sourceId: string; tab: "lyrics" | "mix" | "practice"; route: WorkspaceRoute } | undefined>(undefined);
  const [preparation, setPreparation] = useState<{ requests: OperationRequest[]; blockers: Blocker[]; context?: OperationContext }>();
  const preparationResolve = useRef<((value: boolean) => void) | undefined>(undefined);
  const [preparationBusy, setPreparationBusy] = useState(false);
  const [preparationError, setPreparationError] = useState("");
  const cancelPreparation = () => { preparationResolve.current?.(false); preparationResolve.current = undefined; setPreparation(undefined); setPreparationError(""); };
  useEffect(() => () => { preparationResolve.current?.(false); }, []);
  const preflight: Preflight = async (requests, context) => {
    if (!requests.length) return true;
    const currentRoute = route.current;
    const capabilities = await api<{ operations?: Operation[] }>("/capabilities");
    if (currentRoute !== route.current || context?.isCurrent && !context.isCurrent()) return false;
    const blockers = operationBlockers(capabilities.operations, requests);
    if (!blockers.length) return true;
    preparationResolve.current?.(false);
    setPreparationError(""); setPreparation({ requests, blockers, context });
    return new Promise<boolean>(resolve => { preparationResolve.current = resolve; });
  };
  const continuePreparation = async () => {
    if (!preparation || preparationBusy) return;
    const pending = preparation, resolver = preparationResolve.current;
    setPreparationBusy(true); setPreparationError("");
    try {
      const capabilities = await api<{ operations?: Operation[] }>("/capabilities");
      if (resolver !== preparationResolve.current) return;
      const blockers = operationBlockers(capabilities.operations, pending.requests);
      if (blockers.length) { setPreparation({ ...pending, blockers }); return; }
      const context = pending.context;
      if (context?.isCurrent && !context.isCurrent()) throw new Error("本次输入已变化，请取消准备后核对当前选择并重新执行。");
      if (context?.assetId && context.revision) {
        const current = await api<{ revision: string }>(`/assets/${context.assetId}/${context.revisionPath || "project"}`);
        if (resolver !== preparationResolve.current) return;
        if (current.revision !== context.revision) throw new Error("歌曲版本已变化，请返回当前任务核对；已填写内容会保留。");
      }
      preparationResolve.current = undefined; setPreparation(undefined); resolver?.(true);
    } catch (cause) { if (resolver === preparationResolve.current) setPreparationError((cause as Error).message); }
    finally { setPreparationBusy(false); }
  };
  useEffect(() => {
    if (!ready) return;
    const previous = seenJobs.current;
    seenJobs.current = new Map(state.jobs.map(job => [job.id, job.status]));
    if (previous) { const job = state.jobs.find(job => ["completed", "review"].includes(job.status) && previous.has(job.id) && ["queued", "running"].includes(previous.get(job.id)!)); if (job) setCompletion(job); }
  }, [state.jobs, ready]);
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
      if (value.queue && !value.queue.migrated) {
        let legacy: string[] = [];
        try { const stored = JSON.parse(localStorage.getItem('biliktv-queue') || '[]'); if (Array.isArray(stored)) legacy = stored.filter(id => typeof id === 'string'); } catch {}
        try { value.queue = await post<SingingQueue>('/party/queue', { operation: 'migrate', revision: value.queue.revision, request_id: newRequestId(), legacy_assets: legacy }); }
        catch (cause) { if ((cause as ApiError).status !== 409) throw cause; value.queue = await api<SingingQueue>('/party/queue'); }
        if (value.queue.migrated) { try { localStorage.removeItem('biliktv-queue'); } catch {} }
      }
      if (value.queue) updateQueue(value.queue.entries.filter(e => ['queued', 'current', 'preparing', 'pending'].includes(e.status)).map(e => e.asset_id));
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
  const applyRoute = (target: WorkspaceRoute, replaceHistory = false, assets = state.library) => {
    let asset = target.assetId ? assets.find(item => item.id === target.assetId) : undefined;
    if (asset && ["library", "harmony"].includes(target.page)) {
      asset = projectAsset(asset, assets);
      target = { ...target, assetId: asset.id };
    }
    if (target.assetId && !asset) { setNotice("上次歌曲已不可用，请从曲库选择歌曲。"); target = { page: "library" }; }
    if (target.page === "settings") returnRoute.current = route.current;
    cancelPreparation();
    if (target.page !== "stage") setAutoPlayEntry("");
    setWorkspaceTask(target.task);
    setDirty(false); editActions.current = undefined;
    setPage(target.page); setEditing(target.page === "library" && asset?.kind === "project" ? asset : undefined);
    setWorkTab(target.tab || "lyrics");
    if (target.page === "harmony") setHarmonyId(asset?.id || "");
    if (target.page === "stage" && asset) setCurrentId(asset.id);
    route.current = target;
    const query = new URLSearchParams({ page: target.page, ...(target.assetId ? { song: target.assetId } : {}), ...(target.tab ? { tab: target.tab } : {}), ...(target.task ? { task: target.task } : {}) });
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
    const requested = parseRoute({ page: params.get("page"), assetId: params.get("song") || undefined, tab: params.get("tab") || undefined, task: params.get("task") || undefined });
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
  const queueRequests = useRef(new Map<string, string>());
  const queueAdds = useRef(new Set<string>());
  const addQueue = async (asset: Asset) => {
    if (queueAdds.current.has(asset.id)) return;
    queueAdds.current.add(asset.id);
    const requestId = queueRequests.current.get(asset.id) || newRequestId();
    queueRequests.current.set(asset.id, requestId);
    try {
      const current = await api<SingingQueue>('/party/queue');
      const saved = await post<SingingQueue>('/party/queue', { operation: 'add', revision: current.revision, request_id: requestId, entry: { asset_id: asset.id } });
      queueRequests.current.delete(asset.id);
      setState(previous => ({ ...previous, queue: saved }));
      updateQueue(saved.entries.filter(e => ['queued', 'current', 'preparing', 'pending'].includes(e.status)).map(e => e.asset_id));
      setNotice(`已将「${asset.title}」加入共享演唱队列`);
      return saved;
    } catch (cause) { setNotice((cause as Error).message); }
    finally { queueAdds.current.delete(asset.id); }
  };
  const play = (asset: Asset) => {
    if (asset.kind === "project") { go("library", asset, "practice"); return; }
    navigate(() => { void (async () => {
      const saved = await addQueue(asset); if (!saved) return;
      const entry = saved.entries.at(-1);
      applyRoute({ page: "stage", assetId: asset.id });
      if (entry && !saved.entries.some(item => ["current", "preparing"].includes(item.status))) {
        try { const next = await post<SingingQueue>("/party/queue", { operation: "start", revision: saved.revision, request_id: newRequestId(), entry_id: entry.id }); setState(previous => ({ ...previous, queue: next })); setAutoPlayEntry(entry.id); }
        catch (cause) { setNotice(`已加入队列，开始失败：${(cause as Error).message}。可在该条目重试开始。`); }
      }
    })(); });
  };
  const openAsset = (id: string) => {
    const asset = state.library.find((item) => item.id === id);
    if (asset?.kind === "bundle") go("library");
    else if (asset) asset.kind === "project" ? go("library", asset) : play(asset);
    else void refresh();
  };
  const openWorkspace = (asset: Asset, tab: "lyrics" | "mix" | "practice" = "lyrics") => navigate(() => {
    const project = projectAsset(asset, state.library);
    if (project.kind === "project") { applyRoute({ page: "library", assetId: project.id, tab }); return; }
    const active = state.jobs.find(job => job.source_asset_id === asset.id && job.operation === "workspace" && ["queued", "running"].includes(job.status));
    if (active) { pendingWorkspace.current = { jobId: active.id, sourceId: asset.id, tab, route: route.current }; setNotice(active.stage); return; }
    if (openingWorkspace.current) return;
    openingWorkspace.current = true;
    const origin = route.current;
    void (async () => {
      try {
        const result = await post<{ asset?: Asset; job?: Job }>(`/assets/${asset.id}/workspace`);
        if (result.asset) {
          const updated = [result.asset, ...state.library.filter(item => item.id !== result.asset!.id)];
          setState(previous => ({ ...previous, library: [result.asset!, ...previous.library.filter(item => item.id !== result.asset!.id)] }));
          rememberSong(result.asset.id, songContext(asset.id), true);
          if (route.current === origin) { applyRoute({ page: "library", assetId: result.asset.id, tab }, false, updated); setNotice(""); }
        } else if (result.job) {
          pendingWorkspace.current = { jobId: result.job.id, sourceId: asset.id, tab, route: origin };
          onJob(result.job); setNotice("正在为这段视频准备可编辑工程，完成后可添加歌词、分析和声和调整混音。");
        }
      } catch (cause) { setNotice((cause as Error).message); }
      finally { openingWorkspace.current = false; }
    })();
  });
  useEffect(() => {
    const pending = pendingWorkspace.current;
    const job = pending && state.jobs.find(item => item.id === pending.jobId);
    if (!pending || !job || ["queued", "running"].includes(job.status)) return;
    if (job.status === "completed" && !state.library.some(asset => asset.id === job.asset_id)) return;
    pendingWorkspace.current = undefined;
    if (job.status === "completed" && job.asset_id) {
      rememberSong(job.asset_id, songContext(pending.sourceId), true);
      if (!dirty && route.current === pending.route) { applyRoute({ page: "library", assetId: job.asset_id, tab: pending.tab }); setCompletion(undefined); setNotice(""); }
      else setNotice("编辑工程已准备，可从曲库打开。");
    } else setNotice(job.error || "编辑工程准备已取消，可在任务记录中重试。");
  }, [state.jobs, state.library]);
  const openJob = (job: Job) => {
    const destination = jobDestination(job, state.library);
    if (destination) navigate(() => applyRoute(destination.route)); else void refresh();
  };
  const openTask = (asset: Asset, task: WorkspaceTask) => navigate(() => applyRoute({ page: task === "harmony-review" ? "harmony" : "library", assetId: asset.id, tab: task === "output" ? "mix" : "lyrics", task }));
  const saveReturnToPractice = async () => {
    if (!practiceReturn.current || !editActions.current || navigationSaving) return;
    setNavigationSaving(true); setNavigationError("");
    try { await editActions.current.save(); applyRoute(practiceReturn.current); practiceReturn.current = undefined; }
    catch (cause) { setNavigationError((cause as Error).message); }
    finally { setNavigationSaving(false); }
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
            {completion && <Alert severity="success" onClose={() => setCompletion(undefined)} action={<Button onClick={() => { openJob(completion); setCompletion(undefined); }}>{jobDestination(completion, state.library)?.label || "查看结果"}</Button>}>{jobTitle(completion, state.library)} · 任务已完成</Alert>}
            {navigationError && !pendingNavigation && <Alert severity="error">{navigationError}</Alert>}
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
              {ready && <div hidden={page !== "create" || !!editing}><Create settings={state.settings} capabilities={state.capabilities} onJob={onJob} jobs={state.jobs} openAsset={openAsset} refresh={refresh} preflight={preflight} openJob={openJob} assets={state.library} /></div>}
              {ready && (editing || page === "harmony" && harmonyId || page === "stage" && currentId) && <div className="panel song-workspace-header">
                <Typography variant="h6">{(editing || state.library.find(item => item.id === (page === "harmony" ? harmonyId : currentId)))?.title}</Typography>
                <Stack direction="row" sx={{ gap: 1, flexWrap: "wrap" }}>
                  {([['practice', '练习'], ['lyrics', '歌词'], ['mix', '混音'], ['harmony', '和声']] as const).map(([view, label]) => {
                    const current = editing || state.library.find(item => item.id === (page === "harmony" ? harmonyId : currentId));
                    const asset = current && projectAsset(current, state.library);
                    return <Button key={view} disabled={!asset || asset.kind === "bundle"} variant={(page === "harmony" ? view === "harmony" : !!editing && workTab === view) ? "contained" : "outlined"} onClick={() => { if (asset) view === "harmony" ? go("harmony", asset) : openWorkspace(asset, view); }}>{label}</Button>;
                  })}
                  <Button onClick={() => go("settings")}>准备模型 / 设置</Button>
                  <Button onClick={() => setJobsOpen(true)}>查看任务</Button>
                </Stack><Typography variant="body2" role="status">工程 {(editing?.id || state.library.find(item => item.id === (page === "harmony" ? harmonyId : currentId))?.project_id || harmonyId || currentId).slice(0, 8)} · {dirty ? "有未提交草稿" : "已载入"}</Typography>
              </div>}
              {!ready ? <div className="loading"><CircularProgress /><Typography color="text.secondary">正在连接你的音乐工作室…</Typography></div>
                : editing ? <div>
                  {workTab === "practice" ? <Practice key={editing.id} asset={editing} settings={state.settings} jobs={state.jobs} onJob={onJob} onEdit={() => { practiceReturn.current = { page: "library", assetId: editing.id, tab: "practice" }; go("library", editing, "lyrics"); }} />
                    : workTab === "lyrics" ? <Editor key={`${editing.id}:${workspaceTask || ""}`} initialTask={workspaceTask} returnLabel={practiceReturn.current?.assetId === editing.id ? "保存并回到练习" : undefined} onReturn={practiceReturn.current?.assetId === editing.id ? () => void saveReturnToPractice() : undefined} returning={navigationSaving} asset={editing} settings={state.settings} jobs={state.jobs} onBack={() => go("library")} onDirty={setDirty} onJob={onJob} onActions={onActions} preflight={preflight} />
                    : <Production key={editing.id} asset={editing} settings={state.settings} jobs={state.jobs} onJob={onJob} onDirty={setDirty} onActions={onActions} onBack={() => go("library")} preflight={preflight} />}
                </div> : page === "create" ? null : page === "library" ? <>
                  {parseRoute(readLocal("biliktv-last-workspace"))?.assetId && <Button sx={{ mb: 2 }} onClick={() => { const saved = parseRoute(readLocal("biliktv-last-workspace")); if (saved) navigate(() => applyRoute(saved)); }}>继续上次歌曲</Button>}
                  <Library view={libraryState} onView={onLibraryView} onJob={onJob} jobs={state.jobs} openJob={openJob} onTask={openTask} assets={state.library} onEdit={asset => openWorkspace(asset)} onProduce={asset => openWorkspace(asset, "mix")} onHarmony={asset => go("harmony", asset)} onPlay={play} onQueue={addQueue} onCreate={() => go("create")} refresh={refresh} />
                </> : page === "stage" ? null : page === "harmony" ? <Harmony initialTask={workspaceTask} key={`${harmonyId || "all"}:${workspaceTask || ""}`} assets={state.library} initialAssetId={harmonyId || currentId} jobs={state.jobs} onJob={onJob} onDirty={setDirty} onActions={onActions} onAsset={id => { const asset = state.library.find(item => item.id === id); if (asset) go("harmony", asset); }} onSettings={model => { void preflight([{ id: "harmony", model_id: model }]).catch(cause => setNotice((cause as Error).message)); }} preflight={preflight} onCreate={() => go("create")} /> : <>
                  {returnRoute.current && <Button sx={{ mb: 2 }} onClick={() => { if (returnRoute.current) navigate(() => applyRoute(returnRoute.current!)); }}>返回歌曲工作区</Button>}
                  <Settings settings={state.settings} onSave={settings => setState(previous => ({ ...previous, settings }))} />
                </>}
              {ready && <div hidden={page !== "stage" || !!editing}>
                <PartyStage assets={state.library} queue={state.queue} onQueue={saved => { setState(previous => ({ ...previous, queue: saved })); updateQueue(saved.entries.filter(e => ["queued", "current", "preparing", "pending"].includes(e.status)).map(e => e.asset_id)); }}
                  setCurrentId={setCurrentId} settings={state.settings} onAdd={addQueue} autoPlayEntry={autoPlayEntry}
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
        <Dialog open={!!preparation} onClose={cancelPreparation} fullWidth maxWidth="lg" aria-labelledby="operation-preparation-title">
          <DialogTitle id="operation-preparation-title">{preparation?.context?.label || "当前任务"}所需组件</DialogTitle>
          <DialogContent>
            {preparationError && <Alert severity="error">{preparationError}</Alert>}
            <Alert severity="info" sx={{ mb: 2 }}>{preparation?.blockers.map((blocker, index) => <div key={index}>{blockerLabels[blocker.code] || blockerLabels.unavailable}</div>)}</Alert>
            {preparation && <RuntimePanel preferredModel={preparation.requests.find(request => ["transcribe", "align"].includes(request.id))?.model_id || state.settings.model} focusModel={preparation.blockers.find(blocker => blocker.model_id)?.model_id || preparation.requests.find(request => request.model_id)?.model_id} />}
          </DialogContent>
          <DialogActions><Button onClick={cancelPreparation}>取消并返回</Button><Button variant="contained" disabled={preparationBusy} onClick={() => void continuePreparation()}>{preparationBusy ? "正在检查…" : "准备完成并执行原任务"}</Button></DialogActions>
        </Dialog>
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
        <Dialog open={jobsOpen} onClose={() => setJobsOpen(false)} fullWidth maxWidth="md"><DialogTitle>工作室任务</DialogTitle><DialogContent><Jobs history jobs={editing ? state.jobs.filter(job => (job.project_id || job.source_asset_id || job.asset_id) === editing.id) : state.jobs} assets={state.library} refresh={refresh} openAsset={id => { setJobsOpen(false); openAsset(id); }} openJob={job => { setJobsOpen(false); openJob(job); }} /></DialogContent><DialogActions><Button onClick={() => setJobsOpen(false)}>返回当前工作</Button></DialogActions></Dialog>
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

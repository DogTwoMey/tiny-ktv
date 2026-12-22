import { useEffect, useMemo, useRef, useState } from "react";
import {
  Alert,
  Button,
  Chip,
  Dialog,
  DialogActions,
  DialogContent,
  DialogTitle,
  IconButton,
  LinearProgress,
  Menu,
  MenuItem,
  Select,
  TextField,
  Tooltip,
  Typography,
} from "@mui/material";
import {
  AddRounded,
  CheckCircleOutlineRounded,
  CloseRounded,
  DeleteOutlineRounded,
  DownloadRounded,
  DriveFileRenameOutlineRounded,
  EqualizerRounded,
  FileUploadOutlined,
  GraphicEqRounded,
  LibraryMusicRounded,
  LyricsOutlined,
  MicRounded,
  MoreVertRounded,
  PlaylistAddRounded,
  SearchRounded,
  SortRounded,
  TuneRounded,
} from "@mui/icons-material";
import { api, del, downloadUrl, post, put, uploadBinary } from "../../api";
import type { Preflight } from "../../capabilities";
import { jobDestination, jobTitle, libraryProjects, processingJobs, projectAsset, projectExports, visibleJobs } from "../../jobs";
import { formatTime } from "../../lyrics";
import { singingStatus, type SingingQueue } from "../../party";
import {
  LANGUAGE_OPTIONS,
  type Asset,
  type Job,
  type Project,
  type Settings,
  type StudioCapabilities,
  type StudioTab,
  type WorkspaceTask,
} from "../../types";
import { LIBRARY_SORTS, sortLibrary, unfinishedCount, type LibraryFilterState } from "../../workspace";
import QuickCreateCard from "./QuickCreateCard";
import { isPlayable, matchesSong } from "./songSearch";
import "./library.css";

const JOB_STATUS_LABELS: Record<Job["status"], string> = {
  queued: "排队中",
  running: "处理中",
  review: "已完成",
  completed: "已完成",
  failed: "失败",
  cancelled: "已取消",
};

const LANGUAGE_LABELS: Record<string, string> = Object.fromEntries(
  LANGUAGE_OPTIONS.filter(([code]) => code !== "auto"),
);
const BAND_STEM_IDS = new Set(["drums", "bass", "guitar", "keys", "other"]);

export interface CardBadge {
  label: string;
  tone: "ready" | "accent" | "warning" | "muted";
}

// Build compact, high-density metadata and capability badges for a library song card.
export function describeAssetCard(asset: Asset, exportCount = 0): {
  metaItems: string[];
  tuningItems: string[];
  badges: CardBadge[];
} {
  const metaItems: string[] = [];
  if (asset.artist && !asset.title.toLocaleLowerCase().includes(asset.artist.toLocaleLowerCase())) {
    metaItems.push(asset.artist);
  }
  if (asset.kind !== "project") {
    metaItems.push(asset.kind === "bundle" ? "工程压缩包" : asset.kind === "audio" ? "24-bit 音频" : "视频成片");
  } else if (asset.language && LANGUAGE_LABELS[asset.language]) {
    metaItems.push(LANGUAGE_LABELS[asset.language]);
  }
  if (asset.duration && asset.duration > 0) {
    metaItems.push(formatTime(asset.duration));
  }

  const tuningItems: string[] = [];
  if (asset.mix_key) {
    tuningItems.push(`${asset.mix_key > 0 ? "+" : ""}${asset.mix_key} 半音`);
  }
  if (asset.mix_tempo && Math.abs(asset.mix_tempo - 1) >= 0.01) {
    tuningItems.push(`${Number(asset.mix_tempo.toFixed(2))}×`);
  }

  const badges: CardBadge[] = [];
  if (asset.kind === "project" && !asset.readiness?.includes("工程不可用")) {
    const stems = new Set(asset.stem_kinds || (asset.has_stems ? ["instrumental"] : []));
    const hasGender = stems.has("male") || stems.has("female");
    const hasHarmonyStem = stems.has("harmony");
    const hasBand = [...stems].some((id) => BAND_STEM_IDS.has(id));
    let stemLabel = "原声媒体";
    let stemTone: CardBadge["tone"] = "muted";
    if (hasGender) {
      stemLabel = "男女声分轨";
      if ((asset.singer_count || 0) > 2) stemLabel += ` · ${asset.singer_count}角色`;
      if (hasHarmonyStem) stemLabel += " + 和声";
      stemTone = "ready";
    } else if (hasHarmonyStem) {
      stemLabel = "伴奏 + 独立和声";
      stemTone = "ready";
    } else if (stems.has("instrumental") || asset.has_stems) {
      stemLabel = "已分离伴奏";
      stemTone = "ready";
    }
    if (hasBand && stemTone !== "muted") stemLabel += " + 乐器";
    else if (hasBand) {
      stemLabel = "含外部乐器轨";
      stemTone = "ready";
    }
    badges.push({ label: stemLabel, tone: stemTone });

    const total = asset.cue_count || 0;
    const unaligned = asset.todo?.align || 0;
    if (!total) {
      badges.push({ label: "待添加歌词", tone: "warning" });
    } else if (unaligned > 0) {
      badges.push({ label: `${total} 句 · ${unaligned} 待对齐`, tone: "warning" });
    } else {
      const hasWordTiming = (asset.word_timed_count || 0) >= Math.ceil(total * 0.5);
      const kind = hasWordTiming ? "逐字" : "行级";
      const reviewed = asset.reviewed_count ?? Math.max(0, total - (asset.todo?.["lyrics-review"] ?? total));
      if (reviewed >= total) {
        badges.push({ label: `${total} 句${kind} · 已校完`, tone: "ready" });
      } else if (reviewed > 0) {
        badges.push({ label: `${total} 句${kind} · 已校 ${reviewed}/${total}`, tone: "muted" });
      } else {
        badges.push({ label: `${total} 句${kind}轴`, tone: "muted" });
      }
    }

    if (asset.has_harmony) {
      badges.push({
        label: asset.musical_key ? `${asset.musical_key} 调 · 和弦谱` : "含和弦谱",
        tone: "accent",
      });
    }
  }

  if (exportCount > 0) {
    badges.push({ label: `${exportCount} 个成片`, tone: "accent" });
  }

  return { metaItems, tuningItems, badges };
}

export function JobListPanel({
  jobs,
  assets,
  history = false,
  preflight,
  onOpenJob,
  onRefresh,
}: {
  jobs: Job[];
  assets: Asset[];
  history?: boolean;
  preflight: Preflight;
  onOpenJob: (job: Job) => void;
  onRefresh: () => Promise<void>;
}) {
  const [error, setError] = useState("");
  const [dismissedIds, setDismissedIds] = useState<string[]>([]);
  const [pendingId, setPendingId] = useState("");
  const [nowSec, setNowSec] = useState(() => Date.now() / 1000);
  const active = processingJobs(jobs);

  useEffect(() => {
    if (!active.length) return;
    const timer = window.setInterval(() => setNowSec(Date.now() / 1000), 1000);
    return () => window.clearInterval(timer);
  }, [active.length]);

  const updateJob = async (job: Job, action: "retry" | "cancel") => {
    setPendingId(job.id);
    setError("");
    try {
      if (action === "retry" && !(await preflight({ check: "retry", target: job.id }, { label: "重试任务" }))) return;
      await post(`/jobs/${job.id}/${action}`);
      await onRefresh();
    } catch (cause) {
      setError((cause as Error).message);
    } finally {
      setPendingId("");
    }
  };

  const recentFailed = jobs.filter(
    (j) =>
      j.status === "failed" &&
      !dismissedIds.includes(j.id) &&
      nowSec - j.created_at < 900,
  );
  const displayed = history
    ? visibleJobs(jobs)
    : [...active, ...recentFailed.filter((f) => !active.some((a) => a.id === f.id))];
  if (!history && !displayed.length) return null;

  return (
    <section className="panel jobs-panel">
      <div className="section-heading">
        <div>
          <Typography variant="h6">{history ? "任务记录" : active.length ? "正在处理" : "近期失败"}</Typography>
          <Typography variant="body2" color="text.secondary">
            {history ? "查看制作、对齐与导出进度。" : "可在任务记录中查看详情。"}
          </Typography>
        </div>
        <Chip size="small" label={`${active.length} 个进行中`} variant="outlined" />
      </div>
      {error && (
        <Alert severity="error" sx={{ mb: 1.5 }} onClose={() => setError("")}>
          {error}
        </Alert>
      )}
      {!displayed.length ? (
        <Typography variant="body2" color="text.secondary">
          暂无任务记录。
        </Typography>
      ) : (
        <div className="job-list">
          {displayed.map((job) => {
            const dest = jobDestination(job, assets);
            const result = job.status === "completed" && job.asset_id && assets.find(item => item.id === job.asset_id);
            return (
              <div className="job-row" key={job.id}>
                <div className={`job-icon ${job.status}`}>
                  {job.status === "running" ? (
                    <EqualizerRounded />
                  ) : job.status === "completed" ? (
                    <CheckCircleOutlineRounded />
                  ) : (
                    <GraphicEqRounded />
                  )}
                </div>
                <div className="job-info">
                  <Typography variant="subtitle2">{jobTitle(job, assets)}</Typography>
                  <Typography variant="caption" color={job.error ? "error" : "text.secondary"}>
                    {job.error || job.stage || JOB_STATUS_LABELS[job.status]}
                    {["queued", "running"].includes(job.status) && job.created_at > 0
                      ? ` · 已耗时 ${formatTime(Math.max(0, Math.floor(nowSec - job.created_at)))}`
                      : ""}
                  </Typography>
                  {job.status === "running" && <LinearProgress sx={{ mt: 0.75, maxWidth: 420, height: 3 }} />}
                </div>
                <Chip
                  size="small"
                  label={JOB_STATUS_LABELS[job.status]}
                  color={job.status === "completed" ? "success" : job.status === "failed" ? "error" : "default"}
                  variant="outlined"
                />
                {result && !result.readiness?.some(status => status.endsWith("不可用")) &&
                  ["produce", "preview_mix", "export", "import"].includes(job.operation || "") && (
                    <Button size="small" component="a" href={downloadUrl(result.id)} download>
                      下载文件
                    </Button>
                  )}
                {dest && (
                  <Button size="small" onClick={() => onOpenJob(job)}>
                    {dest.label}
                  </Button>
                )}
                {job.retryable && ["failed", "cancelled"].includes(job.status) && (
                  <Button
                    size="small"
                    disabled={Boolean(pendingId)}
                    onClick={() => void updateJob(job, "retry")}
                  >
                    {pendingId === job.id ? "提交中…" : "重试"}
                  </Button>
                )}
                {!history && job.status === "failed" && (
                  <Button
                    size="small"
                    color="inherit"
                    onClick={() => setDismissedIds((prev) => [...prev, job.id])}
                  >
                    忽略
                  </Button>
                )}
                {["queued", "running"].includes(job.status) && (
                  <Button
                    size="small"
                    color="inherit"
                    aria-label={`取消任务：${jobTitle(job, assets)}`}
                    disabled={Boolean(pendingId)}
                    onClick={() => void updateJob(job, "cancel")}
                  >
                    {pendingId === job.id ? "取消中…" : "取消任务"}
                  </Button>
                )}
              </div>
            );
          })}
        </div>
      )}
    </section>
  );
}

const SORT_TITLES: Record<LibraryFilterState["sort"], string> = {
  opened: "最近访问",
  edited: "最近编辑",
  addedAsc: "最早添加",
  addedDesc: "最新添加",
  todoAsc: "待办最少",
  todoDesc: "待办最多",
};

export async function renameSong(asset: Asset, value: string) {
  const title = value.trim();
  if (!title) throw new Error("请输入歌名");
  const current = await api<Project>(`/assets/${asset.id}/project`);
  if (current.title !== asset.title) {
    throw new Error(`歌名已改为「${current.title}」，请关闭后重新打开重命名。`);
  }
  if (!current.revision) throw new Error("无法确认工程版本，请刷新曲库后重试。");
  return put<Project>(`/assets/${asset.id}/edits`, { revision: current.revision, title });
}

export default function LibraryView({
  assets,
  jobs,
  settings,
  capabilities,
  view,
  queue,
  onOpenRoom,
  onNotice,
  onView,
  onSing,
  onOpenStudio,
  onQueue,
  onJob,
  onOpenJob,
  onOpenSettings,
  preflight,
  refresh,
}: {
  assets: Asset[];
  jobs: Job[];
  settings: Settings;
  capabilities: StudioCapabilities;
  view: LibraryFilterState;
  queue?: SingingQueue;
  onOpenRoom: () => void;
  onNotice: (message: string) => void;
  onView: (view: LibraryFilterState) => void;
  onSing: (asset: Asset) => void;
  onOpenStudio: (asset: Asset, tab?: StudioTab, task?: WorkspaceTask) => void;
  onQueue: (asset: Asset) => void;
  onJob: (job: Job) => void;
  onOpenJob: (job: Job) => void;
  onOpenSettings: () => void;
  preflight: Preflight;
  refresh: () => Promise<void>;
}) {
  const projects = useMemo(() => libraryProjects(assets), [assets]);
  const exportCounts = useMemo(() => {
    const counts = new Map<string, number>();
    for (const asset of assets) {
      if (asset.kind === "project") continue;
      const owner = projectAsset(asset, assets).id;
      if (owner !== asset.id) counts.set(owner, (counts.get(owner) ?? 0) + 1);
    }
    return counts;
  }, [assets]);
  const [adding, setAdding] = useState(false);
  const createOpen = !projects.length || adding;
  const [importOpen, setImportOpen] = useState(false);
  const [hostPath, setHostPath] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [menuAnchor, setMenuAnchor] = useState<{ el: HTMLElement; asset: Asset } | null>(null);
  const [rename, setRename] = useState<{ asset: Asset; title: string }>();
  const [confirmDelete, setConfirmDelete] = useState<Asset | null>(null);
  const zipInput = useRef<HTMLInputElement>(null);
  const searchInput = useRef<HTMLInputElement>(null);
  const isLocal = typeof window !== "undefined" && ["127.0.0.1", "localhost", "[::1]"].includes(window.location.hostname);

  useEffect(() => {
    const frame = requestAnimationFrame(() => {
      const anchor = view.anchor && document.getElementById(`asset-${view.anchor}`);
      if (anchor) anchor.scrollIntoView({ block: "center" });
      else window.scrollTo(0, view.scroll);
    });
    return () => cancelAnimationFrame(frame);
  }, []);

  const leave = (asset: Asset, action: () => void) => {
    onView({ ...view, anchor: asset.id, scroll: window.scrollY });
    action();
  };

  const changeView = (change: Partial<LibraryFilterState>) =>
    onView({ ...view, ...change, anchor: undefined, scroll: 0 });

  const clearQuery = () => {
    changeView({ query: "" });
    searchInput.current?.focus();
  };

  const matchesFilter = (asset: Asset) => {
    if (view.filter === "stems") return Boolean(asset.has_stems);
    if (view.filter === "todo") {
      return asset.todo
        ? Boolean(asset.todo.import || asset.todo.align || asset.todo["lyrics-review"])
        : asset.readiness?.some(status => ["待添加歌词", "待对齐", "待复核"].includes(status));
    }
    if (view.filter === "exports") return exportCounts.has(asset.id);
    return true;
  };

  const filtered = sortLibrary(projects.filter(asset => matchesFilter(asset) && matchesSong(asset, view.query)), view.sort);
  const active = processingJobs(jobs);
  const entries = queue?.entries.filter(e => ["current", "preparing", "queued", "pending"].includes(e.status)) ?? [];
  const playing = entries.find(e => e.status === "current" || e.status === "preparing");
  const affected = confirmDelete ? [confirmDelete, ...projectExports(confirmDelete.id, assets)] : [];
  const inUse = affected.some(item => entries.some(e => e.asset_id === item.id || e.prepared_asset_id === item.id));

  const selected = menuAnchor?.asset;
  const selectedProject = selected?.kind === "project" && !selected.readiness?.includes("工程不可用") ? selected : undefined;

  const canRename = rename?.title.trim() && rename.title.trim() !== rename.asset.title;
  const closeDialog = () => {
    if (busy) return;
    setImportOpen(false);
    setRename(undefined);
    setConfirmDelete(null);
    setError("");
  };

  const submitRename = async () => {
    if (!rename || !canRename || busy) return;
    setBusy(true);
    setError("");
    try {
      const saved = await renameSong(rename.asset, rename.title);
      setRename(undefined);
      onNotice(`已重命名为「${saved.title}」`);
      await refresh();
    } catch (cause) {
      setError((cause as Error).message);
    } finally {
      setBusy(false);
    }
  };

  const submitImport = async (file?: File) => {
    setBusy(true);
    setError("");
    try {
      const job = file
        ? await post<Job>("/assets/import-upload", { upload_id: (await uploadBinary(file, file.name, "project")).id })
        : await post<Job>("/assets/import", { path: hostPath.trim() });
      onJob(job);
      setHostPath("");
      setImportOpen(false);
      onNotice("已提交导入任务，完成后可在曲库查看。");
    } catch (cause) {
      setError((cause as Error).message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="library-page page-enter">
      <header className="library-heading">
        <Typography variant="h5" component="h1">
          我的曲库
          {projects.length > 0 && (
            <span role="status">
              {view.query.trim() || view.filter !== "all" ? `${filtered.length} / ` : ""}{projects.length} 首
            </span>
          )}
        </Typography>
        <div className="library-tools">
          <Button size="small" startIcon={<FileUploadOutlined />} onClick={() => setImportOpen(true)}>
            导入工程
          </Button>
          {projects.length > 0 && (
            <Button
              size="small"
              variant={adding ? "outlined" : "contained"}
              startIcon={adding ? <CloseRounded /> : <AddRounded />}
              data-guide={adding ? undefined : "add"}
              aria-controls="library-create"
              aria-expanded={adding}
              onClick={() => setAdding(!adding)}
            >
              {adding ? "收起添加" : "添加歌曲"}
            </Button>
          )}
        </div>
      </header>

      <div id="library-create" hidden={!createOpen}>
        <QuickCreateCard
          settings={settings}
          capabilities={capabilities}
          onJob={job => {
            onJob(job);
            setAdding(false);
            onNotice("已提交制作任务，完成后可在曲库查看。");
          }}
          preflight={preflight}
          onOpenSettings={onOpenSettings}
        />
      </div>

      {projects.length === 0 ? (
        <JobListPanel preflight={preflight} jobs={jobs} assets={assets} onOpenJob={onOpenJob} onRefresh={refresh} />
      ) : (
        <div className="library-filters">
          <TextField
            size="small"
            placeholder="搜索歌名或歌手"
            value={view.query}
            inputRef={searchInput}
            onChange={event => changeView({ query: event.target.value })}
            onKeyDown={event => {
              if (event.key === "Escape" && !event.nativeEvent.isComposing) clearQuery();
            }}
            slotProps={{
              htmlInput: { "aria-label": "搜索歌名或歌手" },
              input: {
                startAdornment: <SearchRounded sx={{ mr: 1, color: "text.secondary" }} />,
                endAdornment: view.query && (
                  <IconButton size="small" edge="end" aria-label="清除搜索" onClick={clearQuery}>
                    <CloseRounded fontSize="small" />
                  </IconButton>
                ),
              },
            }}
          />
          <Select
            size="small"
            inputProps={{ "aria-label": "曲库排序" }}
            startAdornment={<SortRounded fontSize="small" sx={{ mr: 1 }} />}
            value={view.sort}
            renderValue={sort => SORT_TITLES[sort]}
            onChange={event => changeView({ sort: event.target.value })}
          >
            {Object.entries(LIBRARY_SORTS).map(([id, { label }]) => (
              <MenuItem key={id} value={id}>{label}</MenuItem>
            ))}
          </Select>
          <div className="library-categories" role="group" aria-label="曲库筛选">
            {[
              ["all", "全部"],
              ["stems", "有伴奏"],
              ["todo", "歌词待完善"],
              ["exports", "已导出"],
            ].map(([id, label]) => (
              <Button
                key={id}
                size="small"
                aria-pressed={view.filter === id}
                color={view.filter === id ? "primary" : "inherit"}
                onClick={() => changeView({ filter: id })}
              >
                {label}
              </Button>
            ))}
          </div>
        </div>
      )}

      {projects.length > 0 && !filtered.length && (
        <div className="panel empty-state">
          <LibraryMusicRounded sx={{ fontSize: 40, color: "text.secondary" }} />
          <Typography variant="h6">没有找到匹配的歌曲</Typography>
          <Button onClick={() => changeView({ query: "", filter: "all" })}>清除筛选条件</Button>
        </div>
      )}
      {filtered.length > 0 && (
        <div className="asset-grid">
          {filtered.map((asset) => {
            const activeJobs = active.filter(
              (job) => (job.project_id || job.source_asset_id || job.asset_id) === asset.id,
            );
            const playable = isPlayable(asset);
            const editable = asset.kind === "project" ? !asset.readiness?.includes("工程不可用") : asset.kind === "video" && playable;
            const downloadable = ["bundle", "audio"].includes(asset.kind) && !asset.readiness?.includes("媒体不可用");
            const entry = playing?.asset_id === asset.id ? playing : entries.find(e => e.status === "queued" && e.asset_id === asset.id);
            const summary = describeAssetCard(asset, exportCounts.get(asset.id));
            if (entry) summary.badges.unshift({ label: singingStatus[entry.status], tone: "accent" });
            if (!playable && !downloadable) {
              summary.badges.unshift({ label: editable || asset.kind !== "project" ? "媒体不可用" : "工程不可用", tone: "warning" });
            }
            if ((view.sort === "todoAsc" || view.sort === "todoDesc") && asset.todo) {
              summary.metaItems.push(`${unfinishedCount(asset)} 项未完成`);
            }
            return (
              <article className="asset-card" key={asset.id} id={`asset-${asset.id}`} aria-label={asset.title}>
                <div className="asset-content">
                  <div className="asset-header-row">
                    {editable ? (
                      <button
                        type="button"
                        className="asset-title-btn"
                        title={`编辑：${asset.title}`}
                        onClick={() => leave(asset, () => onOpenStudio(asset))}
                      >
                        {asset.title}
                      </button>
                    ) : (
                      <strong>{asset.title}</strong>
                    )}
                    <IconButton
                      size="small"
                      aria-label={`更多操作：${asset.title}`}
                      aria-haspopup="menu"
                      sx={{ mt: -0.5, mr: -0.75, flexShrink: 0 }}
                      onClick={(event) => setMenuAnchor({ el: event.currentTarget, asset })}
                    >
                      <MoreVertRounded fontSize="small" />
                    </IconButton>
                  </div>

                  {(summary.metaItems.length > 0 || summary.tuningItems.length > 0) && (
                    <div className="asset-meta-line">
                      {summary.metaItems.length > 0 && <span>{summary.metaItems.join(" · ")}</span>}
                      {summary.tuningItems.map((tag) => (
                        <span key={tag} className="asset-tuning-tag">
                          {tag}
                        </span>
                      ))}
                    </div>
                  )}

                  {summary.badges.length > 0 && (
                    <div className="asset-badges">
                      {summary.badges.map((badge) => (
                        <span key={badge.label} className={`asset-badge tone-${badge.tone}`}>
                          {badge.label}
                        </span>
                      ))}
                    </div>
                  )}

                  {activeJobs.map((job) => (
                    <div key={job.id} className="asset-inline-job">
                      <Typography variant="caption" color="primary">
                        {job.stage || "后台处理中…"}
                      </Typography>
                      <LinearProgress sx={{ mt: 0.5, height: 3, borderRadius: 2 }} />
                    </div>
                  ))}

                  <div className="asset-primary-actions">
                    {playable && (
                      <>
                        <Button
                          variant="contained"
                          size="small"
                          startIcon={<MicRounded />}
                          onClick={() => leave(asset, entry ? onOpenRoom : () => onSing(asset))}
                        >
                          {entry ? "进房" : playing ? "点歌进房" : "去欢唱"}
                        </Button>
                        <Tooltip title="加入欢唱队列，留在曲库继续点歌">
                          <Button
                            variant="outlined"
                            size="small"
                            startIcon={<PlaylistAddRounded />}
                            onClick={() => onQueue(asset)}
                          >
                            {entry ? "再点" : "点歌"}
                          </Button>
                        </Tooltip>
                      </>
                    )}
                    {editable && (
                      <Button
                        size="small"
                        startIcon={<TuneRounded />}
                        onClick={() => leave(asset, () => onOpenStudio(asset))}
                      >
                        编辑
                      </Button>
                    )}
                    {downloadable && (
                      <Button
                        size="small"
                        startIcon={<DownloadRounded />}
                        component="a"
                        href={downloadUrl(asset.id)}
                        download
                      >
                        {asset.kind === "bundle" ? "下载工程包" : "下载"}
                      </Button>
                    )}
                  </div>
                </div>
              </article>
            );
          })}
        </div>
      )}

      <Menu
        anchorEl={menuAnchor?.el}
        open={Boolean(menuAnchor)}
        onClose={() => setMenuAnchor(null)}
      >
        {selectedProject && (
          <MenuItem
            onClick={() => {
              setMenuAnchor(null);
              leave(selectedProject, () => onOpenStudio(selectedProject, "lyrics"));
            }}
          >
            <LyricsOutlined fontSize="small" sx={{ mr: 1 }} /> 编辑歌词与时间轴
          </MenuItem>
        )}
        {selectedProject && (
          <MenuItem
            onClick={() => {
              setMenuAnchor(null);
              leave(selectedProject, () => onOpenStudio(selectedProject, "mix", "output"));
            }}
          >
            <DownloadRounded fontSize="small" sx={{ mr: 1 }} /> 导出与成品
          </MenuItem>
        )}
        {selectedProject && (
          <MenuItem
            onClick={() => {
              setMenuAnchor(null);
              setRename({ asset: selectedProject, title: selectedProject.title });
            }}
          >
            <DriveFileRenameOutlineRounded fontSize="small" sx={{ mr: 1 }} /> 重命名歌曲
          </MenuItem>
        )}
        {selected?.kind === "video" && isPlayable(selected) && (
          <MenuItem
            component="a"
            href={downloadUrl(selected.id)}
            download
            onClick={() => setMenuAnchor(null)}
          >
            <DownloadRounded fontSize="small" sx={{ mr: 1 }} /> 下载媒体文件
          </MenuItem>
        )}
        <MenuItem
          sx={{ color: "error.main" }}
          onClick={() => {
            setMenuAnchor(null);
            if (selected) setConfirmDelete(selected);
          }}
        >
          <DeleteOutlineRounded fontSize="small" sx={{ mr: 1 }} /> 删除歌曲
        </MenuItem>
      </Menu>

      <Dialog open={Boolean(rename)} onClose={closeDialog} maxWidth="xs" fullWidth>
        <form onSubmit={event => {
          event.preventDefault();
          void submitRename();
        }}>
          <DialogTitle>重命名歌曲</DialogTitle>
          <DialogContent>
            <TextField
              autoFocus
              fullWidth
              required
              sx={{ mt: 1 }}
              label="歌名"
              value={rename?.title ?? ""}
              disabled={busy}
              onFocus={event => event.target.select()}
              onChange={event => {
                if (rename) setRename({ ...rename, title: event.target.value });
              }}
            />
            {error && <Alert severity="error" sx={{ mt: 2 }}>{error}</Alert>}
          </DialogContent>
          <DialogActions>
            <Button disabled={busy} onClick={closeDialog}>取消</Button>
            <Button type="submit" variant="contained" disabled={busy || !canRename}>
              {busy ? "保存中…" : "保存"}
            </Button>
          </DialogActions>
        </form>
      </Dialog>

      <Dialog open={Boolean(confirmDelete)} onClose={closeDialog} maxWidth="xs" fullWidth>
        <DialogTitle>删除歌曲？</DialogTitle>
        <DialogContent>
          <Typography variant="subtitle1" sx={{ overflowWrap: "anywhere", mb: 1 }}>{confirmDelete?.title}</Typography>
          {inUse ? (
            <Alert severity="warning">歌曲或关联成品在欢唱队列中，请先从队列移除。</Alert>
          ) : (
            <Typography variant="body2">
              将移除曲库记录并永久删除工作室内的相关文件{affected.length > 1 && `（含 ${affected.length - 1} 个关联成品）`}。此操作不可撤销。
            </Typography>
          )}
          {error && <Alert severity="error" sx={{ mt: 2 }}>{error}</Alert>}
        </DialogContent>
        <DialogActions>
          <Button autoFocus disabled={busy} onClick={closeDialog}>取消</Button>
          {inUse ? (
            <Button disabled={busy} variant="contained" onClick={onOpenRoom}>查看队列</Button>
          ) : (
            <Button
              color="error"
              variant="contained"
              disabled={busy}
              onClick={async () => {
                if (!confirmDelete) return;
                setBusy(true);
                setError("");
                try {
                  await del(`/assets/${confirmDelete.id}`);
                  setConfirmDelete(null);
                  onNotice(`已删除「${confirmDelete.title}」`);
                  await refresh();
                } catch (cause) {
                  setError((cause as Error).message);
                } finally {
                  setBusy(false);
                }
              }}
            >
              {busy ? "删除中…" : "确认删除"}
            </Button>
          )}
        </DialogActions>
      </Dialog>

      <Dialog open={importOpen} onClose={closeDialog} fullWidth maxWidth="sm">
        <DialogTitle>{isLocal ? "导入已有工程或成片" : "导入已有工程"}</DialogTitle>
        <DialogContent>
          <Typography variant="body2" color="text.secondary" sx={{ mb: 2 }}>
            上传 tiny-ktv 导出的工程 ZIP 包，继续编辑歌词与混音。普通音视频请在曲库中添加为新歌曲。
          </Typography>
          <Button variant="contained" startIcon={<FileUploadOutlined />} disabled={busy} onClick={() => zipInput.current?.click()}>
            上传工程 ZIP 包
          </Button>
          <input
            ref={zipInput}
            type="file"
            hidden
            accept=".zip"
            onChange={event => {
              const selected = event.target.files?.[0];
              event.target.value = "";
              if (selected) void submitImport(selected);
            }}
          />
          {isLocal && (
            <TextField
              fullWidth
              size="small"
              sx={{ mt: 3 }}
              label="或输入本机文件路径"
              helperText="支持工程 JSON、工程 ZIP 或 MP4 成片的完整路径。"
              value={hostPath}
              disabled={busy}
              onChange={event => setHostPath(event.target.value)}
              onKeyDown={event => {
                if (event.key === "Enter" && !event.nativeEvent.isComposing && hostPath.trim() && !busy) void submitImport();
              }}
            />
          )}
          {busy && <LinearProgress aria-label="正在提交导入任务" sx={{ mt: 2 }} />}
          {error && <Alert severity="error" sx={{ mt: 2 }}>{error}</Alert>}
        </DialogContent>
        <DialogActions>
          <Button disabled={busy} onClick={closeDialog}>取消</Button>
          {isLocal && (
            <Button variant="outlined" disabled={busy || !hostPath.trim()} onClick={() => void submitImport()}>
              从路径导入
            </Button>
          )}
        </DialogActions>
      </Dialog>
    </div>
  );
}

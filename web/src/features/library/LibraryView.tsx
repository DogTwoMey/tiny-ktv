import { useEffect, useRef, useState } from "react";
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
  Stack,
  TextField,
  Tooltip,
  Typography,
} from "@mui/material";
import {
  CheckCircleOutlineRounded,
  CloseRounded,
  DeleteOutlineRounded,
  DownloadRounded,
  EqualizerRounded,
  FileUploadOutlined,
  GraphicEqRounded,
  LibraryMusicRounded,
  MicRounded,
  MoreVertRounded,
  PlaylistAddRounded,
  SearchRounded,
  TuneRounded,
} from "@mui/icons-material";
import { api, del, downloadUrl, post } from "../../api";
import type { Preflight } from "../../capabilities";
import { jobDestination, jobTitle, libraryProjects, processingJobs, projectExports, visibleJobs } from "../../jobs";
import { formatTime } from "../../lyrics";
import type { Asset, Job, Settings, StudioCapabilities } from "../../types";
import { songContext, type LibraryView, type StudioTab } from "../../workspace";
import QuickCreateCard from "./QuickCreateCard";

const JOB_STATUS_LABELS: Record<Job["status"], string> = {
  queued: "排队中",
  running: "处理中",
  review: "已完成",
  completed: "已完成",
  failed: "失败",
  cancelled: "已取消",
};

export function JobListPanel({
  jobs,
  assets,
  history = false,
  onOpenJob,
  onRefresh,
}: {
  jobs: Job[];
  assets: Asset[];
  history?: boolean;
  onOpenJob: (job: Job) => void;
  onRefresh: () => Promise<void>;
}) {
  const [error, setError] = useState("");
  const [dismissedIds, setDismissedIds] = useState<string[]>([]);
  const [nowSec, setNowSec] = useState(() => Date.now() / 1000);
  const active = processingJobs(jobs);

  useEffect(() => {
    if (!active.length) return;
    const timer = window.setInterval(() => setNowSec(Date.now() / 1000), 1000);
    return () => window.clearInterval(timer);
  }, [active.length]);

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
          <Typography variant="h6">{history ? "任务记录" : "正在处理"}</Typography>
          <Typography variant="body2" color="text.secondary">
            {history ? "查看最近制作、对齐与导出任务的进度。" : "后台自动处理中，完成后可直接开唱或进入工作台细调。"}
          </Typography>
        </div>
        <Chip size="small" label={`${processingJobs(jobs).length} 个进行中`} variant="outlined" />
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
                {job.status === "completed" &&
                  job.asset_id &&
                  ["produce", "preview_mix", "export", "import"].includes(job.operation || "") && (
                    <Button size="small" component="a" href={downloadUrl(job.asset_id)} download>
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
                    onClick={async () => {
                      try {
                        await post(`/jobs/${job.id}/retry`);
                        await onRefresh();
                      } catch (cause) {
                        setError((cause as Error).message);
                      }
                    }}
                  >
                    重试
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
                  <Tooltip title="取消任务">
                    <IconButton
                      size="small"
                      aria-label="取消任务"
                      onClick={async () => {
                        try {
                          await post(`/jobs/${job.id}/cancel`);
                          await onRefresh();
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
            );
          })}
        </div>
      )}
    </section>
  );
}

export default function LibraryView({
  assets,
  jobs,
  settings,
  capabilities,
  view,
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
  view: LibraryView;
  onView: (view: LibraryView) => void;
  onSing: (asset: Asset) => void;
  onOpenStudio: (asset: Asset, tab?: StudioTab) => void;
  onQueue: (asset: Asset) => void;
  onJob: (job: Job) => void;
  onOpenJob: (job: Job) => void;
  onOpenSettings: () => void;
  preflight: Preflight;
  refresh: () => Promise<void>;
}) {
  const projects = libraryProjects(assets);
  const [importOpen, setImportOpen] = useState(false);
  const [hostPath, setHostPath] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const [menuAnchor, setMenuAnchor] = useState<{ el: HTMLElement; asset: Asset } | null>(null);
  const [confirmDelete, setConfirmDelete] = useState<Asset | null>(null);
  const zipInput = useRef<HTMLInputElement>(null);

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

  const matchesFilter = (asset: Asset) => {
    if (view.filter === "all") return true;
    if (view.filter === "stems") return Boolean(asset.has_stems);
    if (view.filter === "todo") {
      return Boolean(asset.readiness?.some((r) => ["待添加歌词", "待对齐", "待复核"].includes(r)));
    }
    if (view.filter === "exports") return projectExports(asset.id, assets).length > 0;
    return true;
  };

  const filtered = [...projects]
    .sort((a, b) => (songContext(b.id).openedAt || b.created_at) - (songContext(a.id).openedAt || a.created_at))
    .filter(
      (asset) =>
        asset.title.toLocaleLowerCase().includes(view.query.toLocaleLowerCase()) && matchesFilter(asset),
    );

  return (
    <div className="library-page page-enter">
      {message && (
        <Alert severity="success" sx={{ mb: 2 }} onClose={() => setMessage("")}>
          {message}
        </Alert>
      )}
      {error && (
        <Alert severity="error" sx={{ mb: 2 }} onClose={() => setError("")}>
          {error}
        </Alert>
      )}

      <QuickCreateCard
        settings={settings}
        capabilities={capabilities}
        onJob={onJob}
        preflight={preflight}
        onOpenSettings={onOpenSettings}
        defaultExpanded={projects.length === 0}
      />

      <JobListPanel jobs={jobs} assets={assets} onOpenJob={onOpenJob} onRefresh={refresh} />

      <div className="section-heading" style={{ marginTop: 28 }}>
        <div>
          <Typography variant="h5">我的曲库</Typography>
          <Typography variant="body2" color="text.secondary">
            {projects.length ? `共 ${projects.length} 首歌曲 · 点击「去欢唱」立即开唱，或进「制作工作台」调伴奏与歌词` : "制作完成的歌曲会自动收纳在这里"}
          </Typography>
        </div>
        <Button startIcon={<FileUploadOutlined />} variant="outlined" size="small" onClick={() => setImportOpen(true)}>
          导入已有工程包
        </Button>
      </div>

      {projects.length > 0 && (
        <Stack
          direction={{ xs: "column", sm: "row" }}
          spacing={1.5}
          sx={{ alignItems: { sm: "center" }, justifyContent: "space-between", mb: 2.5 }}
        >
          <TextField
            size="small"
            placeholder="按歌名筛选曲库…"
            value={view.query}
            onChange={(event) => onView({ ...view, query: event.target.value, anchor: undefined, scroll: 0 })}
            sx={{ minWidth: { sm: 280 } }}
            slotProps={{
              input: {
                startAdornment: <SearchRounded sx={{ mr: 1, color: "text.secondary" }} />,
              },
            }}
          />
          <Stack direction="row" sx={{ gap: 0.75, flexWrap: "wrap" }}>
            {[
              ["all", "全部歌曲"],
              ["stems", "已分离伴奏"],
              ["todo", "歌词待完善"],
              ["exports", "已导出成片"],
            ].map(([id, label]) => (
              <Button
                key={id}
                size="small"
                variant={view.filter === id ? "contained" : "outlined"}
                onClick={() => onView({ ...view, filter: id, anchor: undefined, scroll: 0 })}
              >
                {label}
              </Button>
            ))}
          </Stack>
        </Stack>
      )}

      {!filtered.length ? (
        projects.length > 0 ? (
          <div className="panel empty-state">
            <LibraryMusicRounded sx={{ fontSize: 40, color: "text.secondary" }} />
            <Typography variant="h6">没有找到匹配的歌曲</Typography>
            <Button onClick={() => onView({ ...view, query: "", filter: "all" })}>清除筛选条件</Button>
          </div>
        ) : (
          <div className="panel empty-state small">
            <LibraryMusicRounded sx={{ fontSize: 38, color: "text.secondary" }} />
            <Typography variant="subtitle1">你的私人曲库还是空的</Typography>
            <Typography variant="body2" color="text.secondary">
              在上方粘贴 B 站视频链接、上传本地音视频，或点击「一键生成 16 秒离线示例曲」即可立即体验。
            </Typography>
          </div>
        )
      ) : (
        <div className="asset-grid">
          {filtered.map((asset, index) => {
            const exports = projectExports(asset.id, assets);
            const activeJobs = processingJobs(jobs).filter(
              (job) => (job.project_id || job.source_asset_id || job.asset_id) === asset.id,
            );
            const playable = asset.kind !== "bundle";
            return (
              <article className="asset-card" key={asset.id} id={`asset-${asset.id}`}>
                <div className={`asset-cover cover-${index % 4}`}>
                  <div className="cover-lines" />
                  <GraphicEqRounded className="cover-symbol" />
                  <Stack direction="row" spacing={0.75} sx={{ zIndex: 1 }}>
                    <Chip
                      size="small"
                      label={
                        asset.kind === "project"
                          ? asset.has_stems
                            ? "伴奏工程"
                            : "原声工程"
                          : asset.kind === "bundle"
                            ? "压缩包"
                            : "成片媒体"
                      }
                    />
                    {asset.duration ? <Chip size="small" label={formatTime(asset.duration)} /> : null}
                  </Stack>
                  <Tooltip title={playable ? "去 KTV 欢唱房立即开唱" : "下载工程包"}>
                    <button
                      className="cover-play"
                      aria-label={`欢唱 ${asset.title}`}
                      onClick={() =>
                        playable
                          ? leave(asset, () => onSing(asset))
                          : (window.location.href = downloadUrl(asset.id))
                      }
                    >
                      {playable ? <MicRounded /> : <DownloadRounded />}
                    </button>
                  </Tooltip>
                </div>

                <div className="asset-content">
                  <div className="asset-header-row">
                    <button
                      type="button"
                      className="asset-title-btn"
                      title={asset.title}
                      onClick={() =>
                        asset.kind === "bundle"
                          ? (window.location.href = downloadUrl(asset.id))
                          : leave(asset, () => onOpenStudio(asset))
                      }
                    >
                      {asset.title}
                    </button>
                    <IconButton
                      size="small"
                      aria-label="更多操作"
                      onClick={(event) => setMenuAnchor({ el: event.currentTarget, asset })}
                    >
                      <MoreVertRounded fontSize="small" />
                    </IconButton>
                  </div>

                  <Stack direction="row" sx={{ gap: 0.75, flexWrap: "wrap", my: 1 }}>
                    {asset.kind === "project" && (
                      <Chip
                        size="small"
                        variant="outlined"
                        color={asset.cue_count ? "default" : "warning"}
                        label={asset.cue_count ? `${asset.cue_count} 句歌词` : "待添加歌词"}
                      />
                    )}
                    {asset.has_harmony && <Chip size="small" variant="outlined" label="含和弦谱" />}
                    {exports.length > 0 && <Chip size="small" variant="outlined" color="secondary" label={`${exports.length} 个导出成品`} />}
                    {asset.readiness?.includes("待对齐") && <Chip size="small" color="warning" variant="outlined" label="歌词待对齐" />}
                  </Stack>

                  {activeJobs.map((job) => (
                    <Alert key={job.id} severity="info" sx={{ py: 0, mb: 1 }}>
                      {job.stage || "处理中…"}
                    </Alert>
                  ))}

                  <div className="asset-primary-actions">
                    {playable && (
                      <Button
                        variant="contained"
                        size="small"
                        startIcon={<MicRounded />}
                        onClick={() => leave(asset, () => onSing(asset))}
                      >
                        去欢唱
                      </Button>
                    )}
                    {asset.kind !== "bundle" ? (
                      <Button
                        variant="outlined"
                        size="small"
                        startIcon={<TuneRounded />}
                        onClick={() => leave(asset, () => onOpenStudio(asset))}
                      >
                        制作工作台
                      </Button>
                    ) : (
                      <Button
                        variant="outlined"
                        size="small"
                        startIcon={<DownloadRounded />}
                        component="a"
                        href={downloadUrl(asset.id)}
                        download
                      >
                        下载工程包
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
        {menuAnchor?.asset.kind !== "bundle" && (
          <MenuItem
            onClick={() => {
              const target = menuAnchor!.asset;
              setMenuAnchor(null);
              onQueue(target);
            }}
          >
            <PlaylistAddRounded fontSize="small" sx={{ mr: 1 }} /> 加入欢唱队列（不跳转）
          </MenuItem>
        )}
        {menuAnchor?.asset.kind === "project" && (
          <MenuItem
            onClick={() => {
              const target = menuAnchor!.asset;
              setMenuAnchor(null);
              leave(target, () => onOpenStudio(target, "export"));
            }}
          >
            <DownloadRounded fontSize="small" sx={{ mr: 1 }} /> 导出 MP4 / WAV / 分轨包
          </MenuItem>
        )}
        {menuAnchor?.asset && menuAnchor.asset.kind !== "project" && (
          <MenuItem
            component="a"
            href={downloadUrl(menuAnchor.asset.id)}
            download
            onClick={() => setMenuAnchor(null)}
          >
            <DownloadRounded fontSize="small" sx={{ mr: 1 }} /> 下载媒体文件
          </MenuItem>
        )}
        <MenuItem
          sx={{ color: "error.main" }}
          onClick={() => {
            const target = menuAnchor!.asset;
            setMenuAnchor(null);
            setConfirmDelete(target);
          }}
        >
          <DeleteOutlineRounded fontSize="small" sx={{ mr: 1 }} /> 从曲库移除
        </MenuItem>
      </Menu>

      <Dialog open={Boolean(confirmDelete)} onClose={() => !busy && setConfirmDelete(null)} maxWidth="xs" fullWidth>
        <DialogTitle>确认移除歌曲？</DialogTitle>
        <DialogContent>
          <Typography variant="body2" color="text.secondary">
            将从曲库移除「{confirmDelete?.title}」及其关联的工作台生成文件。此操作不可撤销。
          </Typography>
        </DialogContent>
        <DialogActions>
          <Button disabled={busy} onClick={() => setConfirmDelete(null)}>
            取消
          </Button>
          <Button
            color="error"
            variant="contained"
            disabled={busy}
            onClick={async () => {
              if (!confirmDelete) return;
              setBusy(true);
              try {
                await del(`/assets/${confirmDelete.id}`);
                setConfirmDelete(null);
                await refresh();
                setMessage("已从曲库移除");
              } catch (cause) {
                setError((cause as Error).message);
              } finally {
                setBusy(false);
              }
            }}
          >
            确认删除
          </Button>
        </DialogActions>
      </Dialog>

      <Dialog open={importOpen} onClose={() => !busy && setImportOpen(false)} fullWidth maxWidth="sm">
        <DialogTitle>导入已有工程或成片</DialogTitle>
        <DialogContent>
          <Typography variant="body2" color="text.secondary" sx={{ mb: 2 }}>
            选择由其他设备导出的 BiliKTV 工程 ZIP 包即可继续编辑歌词与混音。若文件已在本机磁盘上，也可直接填写本机路径。
          </Typography>
          <Button variant="contained" startIcon={<FileUploadOutlined />} disabled={busy} onClick={() => zipInput.current?.click()}>
            选择工程 ZIP 包上传
          </Button>
          <input
            ref={zipInput}
            type="file"
            hidden
            accept=".zip"
            onChange={(event) => {
              const selected = event.target.files?.[0];
              event.target.value = "";
              if (!selected) return;
              setBusy(true);
              setError("");
              void (async () => {
                try {
                  const uploaded = await api<{ id: string }>("/uploads/project", {
                    method: "POST",
                    headers: {
                      "X-Filename": encodeURIComponent(selected.name),
                      "Content-Type": "application/octet-stream",
                    },
                    body: selected,
                  });
                  const job = await post<Job>("/assets/import-upload", { upload_id: uploaded.id });
                  onJob(job);
                  setImportOpen(false);
                  setMessage("工程包已上传，正在解包并生成预览。");
                } catch (cause) {
                  setError((cause as Error).message);
                } finally {
                  setBusy(false);
                }
              })();
            }}
          />
          <TextField
            fullWidth
            size="small"
            sx={{ mt: 3 }}
            label="或输入本机 JSON / MP4 / ZIP 完整路径（仅限本机浏览器）"
            value={hostPath}
            onChange={(event) => setHostPath(event.target.value)}
          />
        </DialogContent>
        <DialogActions>
          <Button disabled={busy} onClick={() => setImportOpen(false)}>
            取消
          </Button>
          <Button
            variant="outlined"
            disabled={busy || !hostPath.trim()}
            onClick={async () => {
              setBusy(true);
              setError("");
              try {
                onJob(await post<Job>("/assets/import", { path: hostPath.trim() }));
                setImportOpen(false);
                setHostPath("");
                setMessage("已提交本机工程导入任务。");
              } catch (cause) {
                setError((cause as Error).message);
              } finally {
                setBusy(false);
              }
            }}
          >
            从路径导入
          </Button>
        </DialogActions>
      </Dialog>
    </div>
  );
}

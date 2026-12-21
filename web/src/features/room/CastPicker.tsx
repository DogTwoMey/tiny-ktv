import { useEffect, useMemo, useState } from "react";
import { Alert, Button, LinearProgress, Stack, TextField, Typography } from "@mui/material";
import { CastRounded, CheckCircleRounded, TuneRounded } from "@mui/icons-material";
import type { Preflight } from "../../capabilities";
import { activeEditorJob, projectAsset } from "../../jobs";
import { formatTime } from "../../lyrics";
import type { Asset, Job } from "../../types";
import ExportList, { exportTitle } from "../ExportList";
import { matchesSong } from "../library/songSearch";
import CastExport from "./CastExport";

export interface CastLibrary {
  asset?: Asset;
  assets?: Asset[];
  jobs?: Job[];
  preflight?: Preflight;
  onJob?: (job: Job) => void;
  onRefresh?: () => Promise<void>;
  open?: boolean;
}

interface Props extends CastLibrary {
  busy: boolean;
  connected: boolean;
  onCast: (id: string, title: string) => void;
}

export function castGroups(assets: Asset[], current?: Asset) {
  const library = current && !assets.some(a => a.id === current.id) ? [current, ...assets] : assets;
  const groups = new Map<string, { project: Asset; videos: Asset[] }>();
  for (const project of library) {
    if (project.kind === "project") groups.set(project.id, { project, videos: [] });
  }
  const videos = library.filter(a => a.kind === "video" && !a.readiness?.includes("媒体不可用"))
    .sort((a, b) => b.created_at - a.created_at);
  for (const video of videos) {
    const parent = projectAsset(video, library);
    const group = groups.get(parent.id);
    if (group) group.videos.push(video);
    else groups.set(video.id, { project: video, videos: [video] });
  }
  const preferred = current && projectAsset(current, library).id;
  return [...groups.values()].sort((a, b) =>
    Number(b.project.id === preferred) - Number(a.project.id === preferred) ||
    (b.project.edited_at ?? b.project.created_at) - (a.project.edited_at ?? a.project.created_at));
}

export default function CastPicker({
  asset, assets = [], jobs = [], preflight, onJob, onRefresh, open = true, busy, connected, onCast,
}: Props) {
  const [query, setQuery] = useState("");
  const [projectId, setProjectId] = useState("");
  const [videoId, setVideoId] = useState(asset?.id);
  const [editing, setEditing] = useState(false);
  const [jobId, setJobId] = useState("");
  const groups = useMemo(() => castGroups(assets, asset), [assets, asset]);
  const visible = groups.filter(({ project }) => matchesSong(project, query));
  const chosenId = projectId || (asset && projectAsset(asset, assets).id);
  const group = visible.find(g => g.project.id === chosenId);
  const project = group?.project;
  const videos = group?.videos ?? [];
  const video = videos.find(v => v.id === videoId) ?? videos[0];
  const active = project && activeEditorJob(jobs, project.id);
  const tracked = jobs.find(job => job.id === jobId);
  const result = tracked?.status === "completed" && videos.find(v => v.id === tracked.asset_id);
  const canExport = project?.kind === "project" && !project.readiness?.includes("工程不可用");
  const showExport = canExport && (editing || !video);

  useEffect(() => {
    if (result) {
      setEditing(false);
      setVideoId(result.id);
      setJobId("");
    }
  }, [result]);

  return (
    <Stack spacing={1.5} className="cast-picker">
      <div className="cast-heading">
        <Typography variant="h6">投屏成片</Typography>
        <TextField size="small" type="search" label="搜索工程或歌手" value={query}
          onChange={event => setQuery(event.target.value)} />
      </div>
      {visible.length ? (
        <div className="cast-cards" aria-label="投屏工程" role="group">
          {visible.map(({ project: item, videos: versions }) => (
            <button type="button" className="cast-card" key={item.id} title={item.title}
              disabled={busy} aria-pressed={item.id === project?.id}
              onClick={() => {
                if (item.id === project?.id) return;
                setProjectId(item.id);
                setVideoId(undefined);
                setJobId("");
                setEditing(false);
              }}>
              <strong>{item.title}</strong>
              <span>
                {item.kind === "video" ? "独立视频" : versions.length ? `${versions.length} 个成片`
                  : item.readiness?.includes("工程不可用") ? "工程不可用" : "可现场导出"}
                {item.duration ? " · " + formatTime(item.duration) : ""}
                {item.id === project?.id && <CheckCircleRounded fontSize="small" />}
              </span>
            </button>
          ))}
        </div>
      ) : (
        <Typography variant="body2" color="text.secondary">
          {groups.length ? "没有匹配的工程或歌手" : "请先在曲库创建工程或导入成片。"}
        </Typography>
      )}
      {project ? (
        <>
          <div className="cast-heading">
            <Typography variant="subtitle1" sx={{ overflowWrap: "anywhere" }}>{project.title}</Typography>
            {canExport && video && (
              <Button size="small" variant="outlined" startIcon={<TuneRounded />} sx={{ flexShrink: 0 }}
                disabled={busy || !!active} onClick={() => setEditing(!editing)}>
                {editing ? "选择已有成片" : "现场导出"}
              </Button>
            )}
          </div>
          {active && (
            <div role="status">
              <Typography variant="body2">{active.stage || "工程处理中…"}</Typography>
              <LinearProgress sx={{ mt: 1 }} />
            </div>
          )}
          {tracked?.status === "failed" && <Alert severity="error">{tracked.error || "导出失败，请重试。"}</Alert>}
          {tracked?.status === "cancelled" && <Alert severity="info">已取消导出。</Alert>}
          {showExport ? (
            <>
              {!video && <Typography variant="subtitle2">暂无成片 · 现场导出</Typography>}
              {open && <CastExport key={project.id} project={project} disabled={busy || !!active} preflight={preflight}
                onSubmit={job => {
                  setJobId(job.id);
                  onJob?.(job);
                }} />}
            </>
          ) : video ? (
            <ExportList key={project.id} project={project} items={videos} selectedId={video.id}
              onSelect={setVideoId} onRefresh={onRefresh} disabled={busy}>
              <Button variant="contained" startIcon={<CastRounded />} disabled={busy || !connected}
                aria-haspopup="dialog" onClick={() => onCast(video.id, exportTitle(video, project))}>
                投屏所选成片
              </Button>
              {!connected && <Typography variant="caption" color="text.secondary">连接接收设备后即可投屏。</Typography>}
            </ExportList>
          ) : <Alert severity="warning">工程不可用，请在曲库检查工程文件。</Alert>}
        </>
      ) : groups.length > 0 && <Typography variant="body2" color="text.secondary">选择工程卡片，查看成片或现场导出。</Typography>}
    </Stack>
  );
}

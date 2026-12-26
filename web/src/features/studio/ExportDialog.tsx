import { useEffect, useState } from "react";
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
  LinearProgress,
  MenuItem,
  Stack,
  Switch,
  Tab,
  Tabs,
  TextField,
  Typography,
  useMediaQuery,
} from "@mui/material";
import {
  AlbumRounded,
  ArchiveOutlined,
  DownloadRounded,
  GraphicEqRounded,
  MovieCreationOutlined,
} from "@mui/icons-material";
import { api, downloadSubtitles, post, put } from "../../api";
import type { Preflight } from "../../capabilities";
import CountInControls, { DEFAULT_COUNT_IN, prepareCountIn } from "../CountInControls";
import ExportList from "../ExportList";
import { projectExports } from "../../jobs";
import { DEFAULT_MIX_SETTINGS, type Asset, type Job, type MixSettings, type Project, type StudioTab } from "../../types";
import { readLocal, writeLocal } from "../../workspace";

type ExportFormat = "video" | "audio" | "stems" | "project";

const FORMAT_CARDS: {
  id: ExportFormat;
  title: string;
  subtitle: string;
  badge: string;
  short: string;
  icon: React.ReactNode;
}[] = [
  {
    id: "video",
    short: "MP4 视频",
    title: "KTV 视频成片 (MP4)",
    subtitle: "合成当前伴奏混音与视频画面，可选烧录动态卡拉 OK 字幕",
    badge: "最常用",
    icon: <MovieCreationOutlined />,
  },
  {
    id: "audio",
    short: "WAV 音频",
    title: "高音质伴奏 / 混音 (WAV)",
    subtitle: "导出应用升降调、变速与音轨平衡后的 24-bit 无损音频",
    badge: "24-bit 无损",
    icon: <GraphicEqRounded />,
  },
  {
    id: "stems",
    short: "分轨包 ZIP",
    title: "DAW 后期分轨包 (ZIP)",
    subtitle: "输出零点对齐的各声部 WAV、节拍轨、段落标记与混音清单",
    badge: "后期混音",
    icon: <AlbumRounded />,
  },
  {
    id: "project",
    short: "工程包 ZIP",
    title: "完整工程备份 (ZIP)",
    subtitle: "打包原片、分轨、歌词时间轴、和弦谱与练习书签，可跨机导入",
    badge: "备份迁移",
    icon: <ArchiveOutlined />,
  },
];

interface Props {
  open: boolean;
  startOnResults: boolean;
  onClose: () => void;
  onRefresh: () => Promise<void>;
  asset: Asset;
  project: Project;
  assets: Asset[];
  jobs: Job[];
  onProjectChange: (project: Project) => void;
  onFlushPendingSave?: () => Promise<Project>;
  onJob: (job: Job) => void;
  onSing: (asset: Asset) => void;
  onSwitchTab: (tab: StudioTab) => void;
  preflight: Preflight;
}

export default function ExportDialog({
  open,
  startOnResults,
  onClose,
  onRefresh,
  asset,
  project,
  assets,
  jobs,
  onProjectChange,
  onFlushPendingSave,
  onJob,
  onSing,
  onSwitchTab,
  preflight,
}: Props) {
  const savedPrefs = readLocal<{ format: ExportFormat; burn: boolean }>(`biliktv-output:${asset.id}`);
  const [format, setFormat] = useState<ExportFormat>(savedPrefs?.format || "video");
  const compact = useMediaQuery("(max-width:600px)");
  const selectedFormat = FORMAT_CARDS.find((card) => card.id === format);
  const [burn, setBurn] = useState<boolean>(savedPrefs?.burn ?? project.cues.length > 0);
  const [rubberbandReady, setRubberbandReady] = useState(true);
  const [showResults, setShowResults] = useState(startOnResults);
  const [changes, setChanges] = useState<Partial<MixSettings>>({});
  const [countInDraft, setCountInDraft] = useState(DEFAULT_COUNT_IN);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const [trackedJobId, setTrackedJobId] = useState("");

  useEffect(() => {
    writeLocal(`biliktv-output:${asset.id}`, { format, burn });
  }, [asset.id, format, burn]);

  useEffect(() => {
    if (!open) return;
    setChanges({});
    setCountInDraft(DEFAULT_COUNT_IN);
    setShowResults(startOnResults);
    setError("");
    setMessage("");
    let active = true;
    void api<{ quality: { rubberband: boolean } }>(`/assets/${asset.id}/production`)
      .then((info) => {
        if (active) setRubberbandReady(Boolean(info.quality?.rubberband));
      })
      .catch(() => {});
    return () => {
      active = false;
    };
  }, [open, asset.id]);

  const baseMix: MixSettings = project.mix_settings || {
    ...DEFAULT_MIX_SETTINGS,
    key: project.key,
    quality: rubberbandReady ? DEFAULT_MIX_SETTINGS.quality : "standard",
  };
  const mix = { ...baseMix, ...changes };
  const countIn = format === "video" || format === "audio" ? prepareCountIn(countInDraft, project.bpm, mix) : undefined;
  const hasGains = !project.mix_settings || Object.keys(project.mix_settings.gains).length > 0;
  const activeExportJob = jobs.find(
    (job) =>
      (job.project_id || job.source_asset_id || job.asset_id) === asset.id &&
      ["produce", "export"].includes(job.operation || "") &&
      (job.status === "queued" || job.status === "running"),
  );
  const trackedExportJob = trackedJobId ? jobs.find((job) => job.id === trackedJobId) : undefined;
  const pendingExportJob =
    activeExportJob ||
    (trackedExportJob && (trackedExportJob.status === "queued" || trackedExportJob.status === "running")
      ? trackedExportJob
      : undefined);
  const exports = projectExports(asset.id, assets).sort((a, b) => b.created_at - a.created_at);

  useEffect(() => {
    if (activeExportJob && !trackedJobId) {
      setTrackedJobId(activeExportJob.id);
    }
  }, [activeExportJob?.id, trackedJobId]);

  useEffect(() => {
    if (!trackedExportJob || trackedExportJob.status === "queued" || trackedExportJob.status === "running") return;
    setTrackedJobId("");
    if (trackedExportJob.status === "completed") {
      setShowResults(true);
      setMessage("成品已导出。");
    } else if (trackedExportJob.status === "cancelled") {
      setError("导出任务已取消。");
    } else if (trackedExportJob.status === "failed") {
      setError(trackedExportJob.error || "导出失败，请重试。");
    }
  }, [trackedExportJob?.id, trackedExportJob?.status]);

  useEffect(() => {
    if (!message) return;
    const timer = window.setTimeout(() => setMessage(""), 8000);
    return () => window.clearTimeout(timer);
  }, [message]);

  const patchExportMix = (patch: Partial<MixSettings>) => setChanges(current => ({ ...current, ...patch }));

  const handleExport = async () => {
    setBusy(true);
    setError("");
    setMessage("");
    try {
      let current = (await onFlushPendingSave?.()) ?? project;
      const opId = format === "project" ? "export" : "produce";
      if (
        !(await preflight([{ id: opId }], {
          label: "导出成品",
          assetId: asset.id,
          revision: current.revision,
        }))
      ) {
        return;
      }
      if (format !== "project" && Object.keys(changes).length) {
        current = await put<Project>(`/assets/${asset.id}/edits`, {
          revision: current.revision,
          mix_settings: { ...(current.mix_settings || baseMix), ...changes },
        });
        onProjectChange(current);
        setChanges({});
      }
      const lead = countIn && prepareCountIn(countInDraft, current.bpm, current.mix_settings || baseMix);
      if (lead?.error) throw new Error(lead.error.message);
      const job = await post<Job>(`/assets/${asset.id}/produce`, {
        revision: current.revision,
        format,
        ...(current.mix_settings ? { mix: current.mix_settings } : {}),
        ...(lead?.value && { count_in: lead.value }),
        burn_subtitles: format === "video" && burn && current.cues.length > 0,
      });
      setTrackedJobId(job.id);
      onJob(job);
    } catch (cause) {
      setError((cause as Error).message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <Dialog open={open} fullScreen={compact} onClose={() => !busy && onClose()} maxWidth="md" fullWidth>
      <DialogTitle sx={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 1, flexWrap: "wrap" }}>
        <span>导出成片与字幕</span>
        <Chip
          size="small"
          variant="outlined"
          label={`${mix.key === 0 ? "原调" : `${mix.key > 0 ? "+" : ""}${mix.key} 半音`} · ${mix.tempo}× 速度`}
        />
      </DialogTitle>
      <Tabs value={showResults ? "results" : "create"} onChange={(_, tab) => setShowResults(tab === "results")} aria-label="导出操作" sx={{ px: 2 }}>
        <Tab value="create" label="制作与字幕" />
        <Tab value="results" label={`已有成品（${exports.length}）`} />
      </Tabs>
      <DialogContent key={String(showResults)} dividers>
        <Stack spacing={2.5}>
          {error && (
            <Alert severity="error" onClose={() => setError("")}>
              {error}
            </Alert>
          )}
          {message && (
            <Alert severity="success" onClose={() => setMessage("")}>
              {message}
            </Alert>
          )}

          {!showResults && (
            <Stack component="fieldset" disabled={busy} spacing={2.5}>
              {compact ? (
                <TextField
                  select
                  size="small"
                  label="导出格式"
                  value={format}
                  helperText={selectedFormat?.subtitle}
                  disabled={busy}
                  onChange={(event) => setFormat(event.target.value as ExportFormat)}
                >
                  {FORMAT_CARDS.map((card) => <MenuItem key={card.id} value={card.id}>{card.short}</MenuItem>)}
                </TextField>
              ) : (
                <div className="export-cards">
                  {FORMAT_CARDS.map((card) => (
                    <button
                      key={card.id}
                      type="button"
                      className={`export-card ${format === card.id ? "active" : ""}`}
                      aria-pressed={format === card.id}
                      disabled={busy}
                      onClick={() => setFormat(card.id)}
                    >
                      <div className="export-card-top">
                        <span className="icon-tile">{card.icon}</span>
                        <Chip size="small" label={card.badge} variant={format === card.id ? "filled" : "outlined"} />
                      </div>
                      <Typography variant="subtitle1" sx={{ mt: 1 }}>
                        {card.title}
                      </Typography>
                      <Typography variant="body2" color="text.secondary">
                        {card.subtitle}
                      </Typography>
                    </button>
                  ))}
                </div>

              )}

              {format === "video" && (
                <Stack
                  direction={{ xs: "column", sm: "row" }}
                  spacing={1.5}
                  sx={{ alignItems: { sm: "center" }, justifyContent: "space-between" }}
                >
                  <FormControlLabel
                    control={
                      <Switch
                        checked={burn && project.cues.length > 0}
                        disabled={project.cues.length === 0}
                        onChange={(_, checked) => setBurn(checked)}
                      />
                    }
                    label={
                      project.cues.length > 0
                        ? `将动态卡拉 OK 字幕烧录进 MP4 画面（共 ${project.cues.length} 句）`
                        : "当前工程暂无歌词，将仅导出伴奏视频画面"
                    }
                  />
                  {project.cues.length === 0 && (
                    <Button
                      size="small"
                      onClick={() => onSwitchTab("lyrics")}
                    >
                      去添加歌词
                    </Button>
                  )}
                </Stack>
              )}

              {countIn && <CountInControls settings={countIn} onChange={setCountInDraft} disabled={busy} />}

              {format !== "project" && !hasGains && (
                <Alert severity="warning">
                  当前混音配方中所有音轨均处于静音状态，请先在「伴奏与混音」开启至少一条音轨。
                </Alert>
              )}

              {format !== "project" && (
                <details>
                  <summary>
                    音质与节拍器（{mix.sample_rate / 1000} kHz
                    {mix.click ? " · 混入节拍声" : ""}）
                  </summary>
                  <Stack spacing={2} sx={{ mt: 1.5 }}>
                    <Typography variant="body2" color="text.secondary">开始导出时将以下设置保存到工程。</Typography>
                    <div className="option-grid">
                      <TextField
                        select
                        size="small"
                        label="变调音质算法"
                        value={mix.quality}
                        onChange={(e) => patchExportMix({ quality: e.target.value as MixSettings["quality"] })}
                      >
                        <MenuItem value="rubberband" disabled={!rubberbandReady}>
                          Rubber Band · 保持人声共振峰
                        </MenuItem>
                        <MenuItem value="standard">标准重采样</MenuItem>
                      </TextField>
                      <TextField
                        select
                        size="small"
                        label="导出采样率"
                        value={mix.sample_rate}
                        onChange={(e) => patchExportMix({ sample_rate: Number(e.target.value) as 44100 | 48000 })}
                      >
                        <MenuItem value={48000}>48 kHz（视频 / DAW 推荐）</MenuItem>
                        <MenuItem value={44100}>44.1 kHz（纯音乐标准）</MenuItem>
                      </TextField>
                    </div>

                    <FormControlLabel
                      label="在导出音频中混入节拍提示音（DAW 分轨包始终附带独立节拍轨）"
                      control={
                        <Checkbox
                          size="small"
                          checked={mix.click}
                          onChange={(_, click) => patchExportMix({ click })}
                        />
                      }
                    />

                    {(mix.click || format === "stems") && (
                      <div className="option-grid">
                        <TextField
                          select
                          size="small"
                          label="节拍来源"
                          value={mix.click_source || "fixed"}
                          onChange={(e) => patchExportMix({ click_source: e.target.value as "fixed" | "structure" })}
                        >
                          <MenuItem value="fixed">手动固定 BPM</MenuItem>
                          <MenuItem value="structure">使用和弦谱面已分析的节拍结构</MenuItem>
                        </TextField>
                        <TextField
                          size="small"
                          type="number"
                          label="BPM（曲速）"
                          value={mix.bpm ?? ""}
                          slotProps={{ htmlInput: { min: 40, max: 240 } }}
                          onChange={(e) =>
                            patchExportMix({ bpm: e.target.value === "" ? null : Number(e.target.value) })
                          }
                        />
                        <TextField
                          size="small"
                          type="number"
                          label="每小节拍数"
                          value={mix.beats_per_bar}
                          slotProps={{ htmlInput: { min: 2, max: 12 } }}
                          onChange={(e) => patchExportMix({ beats_per_bar: Number(e.target.value) })}
                        />
                        <TextField
                          size="small"
                          type="number"
                          label="起拍偏移（秒）"
                          value={mix.beat_offset}
                          slotProps={{ htmlInput: { min: 0, step: 0.01 } }}
                          onChange={(e) => patchExportMix({ beat_offset: Number(e.target.value) })}
                        />
                      </div>
                    )}
                  </Stack>
                </details>
              )}

              {project.cues.length > 0 && (
                <Stack direction="row" spacing={0.5} sx={{ alignItems: "center", flexWrap: "wrap" }}>
                  <Typography variant="caption" color="text.secondary">
                    单独下载外挂字幕：
                  </Typography>
                  {(["ass", "lrc", "srt"] as const).map((ext) => (
                    <Button
                      key={ext}
                      disabled={busy}
                      size="small"
                      variant="outlined"
                      onClick={async () => {
                        try {
                          await onFlushPendingSave?.();
                          await downloadSubtitles(asset.id, ext);
                        } catch (cause) {
                          setError((cause as Error).message);
                        }
                      }}
                    >
                      .{ext.toUpperCase()}
                    </Button>
                  ))}
                </Stack>
              )}
            </Stack>
          )}

          {pendingExportJob && (
            <Alert severity="info" icon={<CircularProgress size={18} />}>
              <div>正在后台导出：{pendingExportJob.stage || "正在合成音视频…"}</div>
              <LinearProgress sx={{ mt: 1, height: 4, borderRadius: 2 }} />
            </Alert>
          )}

          {showResults && (exports.length > 0 ? (
            <ExportList
              project={asset}
              items={exports}
              disabled={busy || !!pendingExportJob}
              onRefresh={onRefresh}
              onSing={onSing}
            />
          ) : (
            <Typography color="text.secondary">暂无成品。选择「制作与字幕」导出视频、音频或工程包。</Typography>
          ))}
        </Stack>
      </DialogContent>
      <DialogActions>
        <Button disabled={busy} onClick={onClose}>关闭</Button>
        {!showResults && (
          <Button
            variant="contained"
            startIcon={busy || pendingExportJob ? <CircularProgress size={18} color="inherit" /> : <DownloadRounded />}
            disabled={busy || !!pendingExportJob || !!countIn?.error || (format !== "project" && !hasGains)}
            onClick={() => void handleExport()}
          >
            {pendingExportJob ? "后台导出中…" : busy ? "正在提交…" : "导出 " + selectedFormat?.short}
          </Button>
        )}
      </DialogActions>
    </Dialog>
  );
}

import { useEffect, useState } from "react";
import {
  Alert,
  Button,
  Chip,
  CircularProgress,
  FormControlLabel,
  LinearProgress,
  Stack,
  Switch,
  Typography,
} from "@mui/material";
import {
  AlbumRounded,
  ArchiveOutlined,
  DownloadRounded,
  GraphicEqRounded,
  MicRounded,
  MovieCreationOutlined,
  TuneRounded,
} from "@mui/icons-material";
import { api, ApiError, downloadSubtitles, downloadUrl, post } from "../../api";
import type { Preflight } from "../../capabilities";
import { projectExports } from "../../jobs";
import type { Asset, Job, Project } from "../../types";
import { readLocal, writeLocal, type StudioTab } from "../../workspace";

type ExportFormat = "video" | "audio" | "stems" | "project";

const FORMAT_CARDS: {
  id: ExportFormat;
  title: string;
  subtitle: string;
  badge: string;
  icon: React.ReactNode;
}[] = [
  {
    id: "video",
    title: "KTV 视频成片 (MP4)",
    subtitle: "合成当前伴奏混音与视频画面，可选烧录动态卡拉 OK 字幕，适合直接播放或大屏投屏",
    badge: "最常用",
    icon: <MovieCreationOutlined />,
  },
  {
    id: "audio",
    title: "高音质伴奏 / 混音 (WAV)",
    subtitle: "导出经过升降调、变速与音轨平衡后的 24-bit 无损立体声音频",
    badge: "24-bit 无损",
    icon: <GraphicEqRounded />,
  },
  {
    id: "stems",
    title: "DAW 后期分轨包 (ZIP)",
    subtitle: "输出零点对齐的各声部 WAV 分轨、节拍轨、段落标记与混音参数清单",
    badge: "后期混音",
    icon: <AlbumRounded />,
  },
  {
    id: "project",
    title: "完整可迁移工程包 (ZIP)",
    subtitle: "打包原片、分轨、歌词时间轴、和弦谱与练习书签，可在其他电脑导入继续编辑",
    badge: "备份迁移",
    icon: <ArchiveOutlined />,
  },
];

interface Props {
  asset: Asset;
  project: Project;
  assets: Asset[];
  jobs: Job[];
  onProjectChange?: (project: Project) => void;
  onJob: (job: Job) => void;
  onSing: (asset: Asset) => void;
  onSwitchTab: (tab: StudioTab) => void;
  preflight: Preflight;
}

export default function ExportWorkbench({
  asset,
  project,
  assets,
  jobs,
  onProjectChange,
  onJob,
  onSing,
  onSwitchTab,
  preflight,
}: Props) {
  const savedPrefs = readLocal<{ format: ExportFormat; burn: boolean }>(`biliktv-output:${asset.id}`);
  const [format, setFormat] = useState<ExportFormat>(savedPrefs?.format || "video");
  const [burn, setBurn] = useState<boolean>(savedPrefs?.burn ?? project.cues.length > 0);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");

  useEffect(() => {
    writeLocal(`biliktv-output:${asset.id}`, { format, burn });
  }, [asset.id, format, burn]);

  // Ensure revision reflects any changes saved in sibling tabs (e.g. Harmony).
  useEffect(() => {
    if (!onProjectChange) return;
    let active = true;
    void api<Project>(`/assets/${asset.id}/project`)
      .then((fresh) => {
        if (active && fresh.revision !== project.revision) onProjectChange(fresh);
      })
      .catch(() => {});
    return () => {
      active = false;
    };
  }, [asset.id]);

  const mix = project.mix_settings;
  const hasGains = !mix || Object.keys(mix.gains).length > 0;
  const activeExportJob = jobs.find(
    (job) =>
      (job.project_id || job.source_asset_id || job.asset_id) === asset.id &&
      ["produce", "export"].includes(job.operation || "") &&
      (job.status === "queued" || job.status === "running"),
  );
  const exports = projectExports(asset.id, assets).sort((a, b) => b.created_at - a.created_at);

  const handleExport = async () => {
    setBusy(true);
    setError("");
    setMessage("");
    try {
      const opId = format === "project" ? "export" : "produce";
      if (
        !(await preflight([{ id: opId }], {
          label: "导出成品",
          assetId: asset.id,
          revision: project.revision,
        }))
      ) {
        return;
      }
      const submitProduce = async (rev?: string) =>
        post<Job>(`/assets/${asset.id}/produce`, {
          ...(rev ? { revision: rev } : {}),
          format,
          ...(mix ? { mix } : {}),
          burn_subtitles: format === "video" && burn,
        });
      let job: Job;
      try {
        job = await submitProduce(project.revision);
      } catch (err) {
        if ((err as ApiError).status === 409) {
          const fresh = await api<Project>(`/assets/${asset.id}/project`);
          onProjectChange?.(fresh);
          job = await submitProduce(fresh.revision);
        } else {
          throw err;
        }
      }
      onJob(job);
      setMessage("已开始后台导出，完成后将自动出现在下方「已生成的成品」列表中。");
    } catch (cause) {
      setError((cause as Error).message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <Stack spacing={3} className="export-workbench">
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

      <section className="panel production-panel">
        <div className="section-heading">
          <div>
            <Typography variant="h6">选择导出格式</Typography>
            <Typography variant="body2" color="text.secondary">
              导出将自动使用当前工程已保存的音轨音量、升降调与歌词字幕样式。
            </Typography>
          </div>
          <Stack direction="row" spacing={1} sx={{ alignItems: "center", flexWrap: "wrap" }}>
            <Chip
              size="small"
              variant="outlined"
              label={
                mix
                  ? `${mix.key === 0 ? "原调" : `${mix.key > 0 ? "+" : ""}${mix.key} 半音`} · ${mix.tempo}× 速度`
                  : "默认原调原速"
              }
            />
            <Button size="small" startIcon={<TuneRounded />} onClick={() => onSwitchTab("mix")}>
              调整混音配方
            </Button>
          </Stack>
        </div>

        <div className="export-cards">
          {FORMAT_CARDS.map((card) => (
            <button
              key={card.id}
              type="button"
              className={`export-card ${format === card.id ? "active" : ""}`}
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

        {format === "video" && (
          <Stack
            direction={{ xs: "column", sm: "row" }}
            spacing={2}
            sx={{ mt: 2.5, alignItems: { sm: "center" }, justifyContent: "space-between" }}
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
                  ? `将动态歌词字幕直接烧录进 MP4 画面（共 ${project.cues.length} 句）`
                  : "当前工程暂无歌词，将仅导出伴奏画面（可先去「歌词与时间轴」添加）"
              }
            />
            {project.cues.length === 0 && (
              <Button size="small" onClick={() => onSwitchTab("lyrics")}>
                去添加歌词
              </Button>
            )}
          </Stack>
        )}

        {format !== "project" && !hasGains && (
          <Alert severity="warning" sx={{ mt: 2 }}>
            当前混音配方中未启用任何音轨，请先在「音轨与混音」中打开至少一条音轨。
          </Alert>
        )}

        <Stack direction="row" spacing={1.5} sx={{ mt: 3, alignItems: "center", flexWrap: "wrap" }}>
          <Button
            variant="contained"
            size="large"
            startIcon={busy || activeExportJob ? <CircularProgress size={18} color="inherit" /> : <DownloadRounded />}
            disabled={busy || Boolean(activeExportJob) || (format !== "project" && !hasGains)}
            onClick={() => void handleExport()}
          >
            {activeExportJob ? "正在后台渲染导出…" : `导出 ${FORMAT_CARDS.find((c) => c.id === format)?.title.split(" ")[0]}`}
          </Button>

          {project.cues.length > 0 && (
            <Stack direction="row" spacing={0.5} sx={{ alignItems: "center" }}>
              <Typography variant="caption" color="text.secondary" sx={{ ml: 1 }}>
                单独下载字幕文件：
              </Typography>
              {(["ass", "lrc", "srt"] as const).map((ext) => (
                <Button
                  key={ext}
                  size="small"
                  onClick={() => void downloadSubtitles(asset.id, ext).catch((c) => setError((c as Error).message))}
                >
                  .{ext.toUpperCase()}
                </Button>
              ))}
            </Stack>
          )}
        </Stack>

        {activeExportJob && (
          <div style={{ marginTop: 16 }}>
            <Typography variant="caption" color="text.secondary">
              {activeExportJob.stage || "正在合成音视频…"}
            </Typography>
            <LinearProgress sx={{ mt: 0.75, height: 4, borderRadius: 2 }} />
          </div>
        )}
      </section>

      <section className="panel production-panel">
        <Typography variant="h6" sx={{ mb: 0.5 }}>
          已生成的成品（{exports.length}）
        </Typography>
        <Typography variant="body2" color="text.secondary" sx={{ mb: 2 }}>
          此歌曲导出的所有 MP4、WAV 与分轨包都保存在这里，随时可下载或送到欢唱房投屏。
        </Typography>

        {!exports.length ? (
          <Typography variant="body2" color="text.secondary">
            尚未导出过成品文件。其实无需导出 MP4，点击右上角「去欢唱」也可以直接在欢唱房实时消原唱演唱！
          </Typography>
        ) : (
          <div className="job-list">
            {exports.map((item) => (
              <div className="job-row" key={item.id}>
                <div className="job-info">
                  <Typography variant="subtitle2">{item.title}</Typography>
                  <Typography variant="caption" color="text.secondary">
                    {item.kind === "video"
                      ? "MP4 视频成片"
                      : item.kind === "audio"
                        ? "24-bit WAV 音频"
                        : "ZIP 压缩包"}{" "}
                    · {new Date(item.created_at * 1000).toLocaleString("zh-CN")}
                  </Typography>
                </div>
                {item.kind !== "bundle" && (
                  <Button size="small" startIcon={<MicRounded />} onClick={() => onSing(item)}>
                    去欢唱 / 投屏
                  </Button>
                )}
                <Button
                  size="small"
                  variant="outlined"
                  startIcon={<DownloadRounded />}
                  component="a"
                  href={downloadUrl(item.id)}
                  download
                >
                  下载到本地
                </Button>
              </div>
            ))}
          </div>
        )}
      </section>
    </Stack>
  );
}

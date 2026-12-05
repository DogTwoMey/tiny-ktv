import { useEffect, useRef, useState } from "react";
import {
  Alert,
  Button,
  Checkbox,
  Chip,
  CircularProgress,
  FormControlLabel,
  IconButton,
  MenuItem,
  Slider,
  Stack,
  TextField,
  Tooltip,
  Typography,
} from "@mui/material";
import {
  AddRounded,
  AutoFixHighRounded,
  DeleteOutlineRounded,
  FileUploadOutlined,
  GraphicEqRounded,
  PlayArrowRounded,
  SaveOutlined,
} from "@mui/icons-material";
import { api, mediaUrl, post, put } from "../../api";
import type { Preflight } from "../../capabilities";
import { formatTime } from "../../lyrics";
import Player from "../../Player";
import type { Asset, Job, MixMarker, MixSettings, Project, Settings } from "../../types";
import { songContext, type EditActions } from "../../workspace";

// #region Types
interface ProductionInfo {
  stems: { id: string; label: string; available: boolean }[];
  mix_defaults: MixSettings;
  quality: { rubberband: boolean };
  can_separate: boolean;
  inference?: { device: string; stages?: { model: string; backend: string }[] };
}

type PreparedPreset = { ids: string[]; label: string };

interface Props {
  asset: Asset;
  project: Project;
  settings: Settings;
  jobs: Job[];
  onProjectChange: (project: Project) => void;
  onSaveStatus: (status: "saved" | "saving" | "dirty" | "error") => void;
  onDirty: (dirty: boolean) => void;
  onActions?: (actions: EditActions) => void;
  onJob: (job: Job) => void;
  preflight: Preflight;
}

const EXTERNAL_STEMS: [string, string][] = [
  ["harmony", "和声 / 伴唱"],
  ["drums", "鼓组"],
  ["bass", "贝司"],
  ["guitar", "吉他"],
  ["keys", "键盘 / 钢琴"],
  ["other", "其他乐器"],
];
// #endregion

// #region Component
export default function MixWorkbench({
  asset,
  project,
  settings,
  jobs,
  onProjectChange,
  onSaveStatus,
  onDirty,
  onActions,
  onJob,
  preflight,
}: Props) {
  const [info, setInfo] = useState<ProductionInfo>();
  const [mix, setMix] = useState<MixSettings | undefined>(project.mix_settings);
  const [time, setTime] = useState(() => songContext(asset.id).time);
  const [seek, setSeek] = useState<{ time: number; key: number }>();
  const [mixResetKey, setMixResetKey] = useState(0);
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const [mode, setMode] = useState<"all" | "male" | "female">("all");
  const [modelId, setModelId] = useState<"vocal" | "gender">("vocal");
  const [quality, setQuality] = useState<"standard" | "quality">("standard");
  const [stemName, setStemName] = useState("harmony");
  const [previewJobId, setPreviewJobId] = useState("");
  const [previewAssetId, setPreviewAssetId] = useState("");
  const [readyPreset, setReadyPreset] = useState<PreparedPreset>();

  const stemInput = useRef<HTMLInputElement>(null);
  const dirtyRef = useRef(false);
  const savingRef = useRef(false);
  const latestMixRef = useRef<MixSettings | undefined>(mix);
  const latestRevisionRef = useRef(project.revision);
  const pendingPresetRef = useRef<(PreparedPreset & { jobId: string }) | undefined>(undefined);
  const seenStemJobRef = useRef<string | undefined>(undefined);

  latestMixRef.current = mix;
  latestRevisionRef.current = project.revision;

  const activeJob = jobs.find(
    (job) =>
      (job.project_id || job.source_asset_id || job.asset_id) === asset.id &&
      (job.status === "queued" || job.status === "running"),
  );

  const loadProduction = async (applyPreset?: PreparedPreset) => {
    try {
      const details = await api<ProductionInfo>(`/assets/${asset.id}/production`);
      setInfo(details);
      setMix((current) => {
        if (applyPreset) {
          const base = current || details.mix_defaults;
          return { ...base, gains: Object.fromEntries(applyPreset.ids.map((id) => [id, 0])) };
        }
        return current || project.mix_settings || details.mix_defaults;
      });
      setMixResetKey((v) => v + 1);
    } catch (cause) {
      setError((cause as Error).message);
    }
  };

  useEffect(() => {
    seenStemJobRef.current = jobs.find(
      (job) =>
        (job.project_id || job.source_asset_id || job.asset_id) === asset.id &&
        ["separate", "stem"].includes(job.operation || "") &&
        job.status === "completed",
    )?.id;
    void loadProduction();
  }, [asset.id]);

  // Reload stems automatically when separation or external stem import completes.
  useEffect(() => {
    const finished = jobs.find(
      (job) =>
        (job.project_id || job.source_asset_id || job.asset_id) === asset.id &&
        ["separate", "stem"].includes(job.operation || "") &&
        job.status === "completed",
    );
    if (!finished || finished.id === seenStemJobRef.current) return;
    seenStemJobRef.current = finished.id;
    const preset = pendingPresetRef.current;
    pendingPresetRef.current = undefined;
    void (async () => {
      const freshProject = await api<Project>(`/assets/${asset.id}/project`);
      onProjectChange(freshProject);
      if (preset && preset.jobId === finished.id && !dirtyRef.current) {
        await loadProduction(preset);
        markDirty(true);
        setMessage(`已自动启用「${preset.label}」配方。`);
      } else {
        if (preset && preset.jobId === finished.id) setReadyPreset(preset);
        await loadProduction();
        setMessage("新分轨已就绪。");
      }
    })();
  }, [jobs, asset.id]);

  // Watch 20-second audition job completion.
  useEffect(() => {
    if (!previewJobId) return;
    const job = jobs.find((item) => item.id === previewJobId);
    if (!job) return;
    if (job.status === "completed" && job.asset_id) {
      setPreviewAssetId(job.asset_id);
      setPreviewJobId("");
    } else if (job.status === "failed" || job.status === "cancelled") {
      setError(job.error || "试听生成已取消");
      setPreviewJobId("");
    }
  }, [jobs, previewJobId]);

  const markDirty = (value: boolean) => {
    dirtyRef.current = value;
    onDirty(value);
    onSaveStatus(value ? "dirty" : "saved");
    if (value) setPreviewAssetId("");
  };

  const updateMix = (patch: Partial<MixSettings>) => {
    setMix((prev) => {
      if (!prev) return prev;
      const next = { ...prev, ...patch };
      latestMixRef.current = next;
      return next;
    });
    markDirty(true);
  };

  const persistMix = async (): Promise<Project> => {
    const snapshot = latestMixRef.current;
    if (!snapshot) throw new Error("混音配置尚未载入");
    if (!dirtyRef.current) return project;
    if (activeJob) throw new Error("请等待当前后台处理完成后再保存");
    if (savingRef.current) return project;
    savingRef.current = true;
    onSaveStatus("saving");
    try {
      const cleanedMarkers = snapshot.markers
        .map((m) => ({
          time: Math.max(0, Math.round(Number(m.time || 0) * 100) / 100),
          label: m.label.trim() || "段落",
        }))
        .sort((a, b) => a.time - b.time);
      const saved = await put<Project>(`/assets/${asset.id}/edits`, {
        revision: latestRevisionRef.current,
        mix_settings: { ...snapshot, markers: cleanedMarkers },
      });
      latestRevisionRef.current = saved.revision;
      onProjectChange(saved);
      if (latestMixRef.current === snapshot) {
        dirtyRef.current = false;
        onDirty(false);
        onSaveStatus("saved");
      } else {
        onSaveStatus("dirty");
      }
      return saved;
    } catch (cause) {
      onSaveStatus("error");
      throw cause;
    } finally {
      savingRef.current = false;
      if (dirtyRef.current && !activeJob) {
        setTimeout(() => void persistMix().catch((c) => setError((c as Error).message)), 400);
      }
    }
  };

  // Debounced auto-save so adjustments persist without manual commit rituals.
  useEffect(() => {
    if (!dirtyRef.current || activeJob || !mix) return;
    const timer = setTimeout(() => {
      void persistMix().catch((cause) => setError((cause as Error).message));
    }, 900);
    return () => clearTimeout(timer);
  }, [mix, activeJob]);

  useEffect(() => {
    onActions?.({
      save: persistMix,
      discard: () => {
        setMix(project.mix_settings || info?.mix_defaults);
        markDirty(false);
      },
    });
  });

  const preparePreset = (ids: string[], label: string) => {
    void (async () => {
      if (activeJob) {
        setError("当前歌曲有任务正在运行，请稍候。");
        return;
      }
      setBusy("separate");
      setError("");
      try {
        const separateMode = ids.includes("female") ? "male" : ids.includes("male") ? "female" : "all";
        const selectedModel = separateMode === "all" ? "vocal" : "gender";
        if (
          !(await preflight([{ id: "separate", model_id: selectedModel }], {
            label: `提取${label}`,
            assetId: asset.id,
            revision: project.revision,
          }))
        ) {
          return;
        }
        if (dirtyRef.current) await persistMix();
        const job = await post<Job>(`/assets/${asset.id}/separate`, {
          mode: separateMode,
          quality: "standard",
          model_id: selectedModel,
        });
        pendingPresetRef.current = { jobId: job.id, ids, label };
        onJob(job);
        setMessage(`正在提取「${label}」所需分轨，完成后将自动切换。`);
      } catch (cause) {
        setError((cause as Error).message);
      } finally {
        setBusy("");
      }
    })();
  };

  if (!info || !mix) {
    return (
      <div className="loading">
        <CircularProgress size={22} />
        <Typography color="text.secondary">正在加载音轨与混音台…</Typography>
      </div>
    );
  }

  const updateMarker = (index: number, patch: Partial<MixMarker>) => {
    updateMix({
      markers: mix.markers.map((item, i) => (i === index ? { ...item, ...patch } : item)),
    });
  };

  return (
    <div className="mix-workbench">
      {error && (
        <Alert severity="error" sx={{ mb: 2 }} onClose={() => setError("")}>
          {error}
        </Alert>
      )}
      {message && (
        <Alert severity="success" sx={{ mb: 2 }} onClose={() => setMessage("")}>
          {message}
        </Alert>
      )}
      {activeJob && (
        <Alert severity="info" sx={{ mb: 2 }}>
          后台处理中：{activeJob.stage || activeJob.title}（播放试听不受影响）
        </Alert>
      )}
      {readyPreset && (
        <Alert
          severity="info"
          sx={{ mb: 2 }}
          action={
            <Button
              size="small"
              onClick={() => {
                updateMix({ gains: Object.fromEntries(readyPreset.ids.map((id) => [id, 0])) });
                setReadyPreset(undefined);
              }}
            >
              立即应用
            </Button>
          }
        >
          「{readyPreset.label}」分轨已准备完成。
        </Alert>
      )}
      {!Object.keys(mix.gains).length && (
        <Alert severity="warning" sx={{ mb: 2 }}>
          当前所有音轨均已静音，请至少开启一条音轨以便试听与导出。
        </Alert>
      )}

      <div className="production-grid">
        <Stack spacing={2.5}>
          <Player
            asset={asset}
            project={project}
            settings={settings}
            compact
            seek={seek}
            onPreparePreset={info.can_separate ? preparePreset : undefined}
            onTime={setTime}
            mixResetKey={mixResetKey}
            initialTime={time}
            mixRecipe={mix}
            onTrackMixChange={(gains, singer_gains, singer_solo) => updateMix({ gains, singer_gains, singer_solo })}
          />

          <section className="panel production-panel">
            <div className="section-heading">
              <div>
                <Typography variant="h6">升降调与变速试听</Typography>
                <Typography variant="body2" color="text.secondary">
                  上方音轨音量可实时试听；调整升降调或速度后，可生成当前位置 20 秒的高保真处理效果。
                </Typography>
              </div>
              {dirtyRef.current && (
                <Button
                  size="small"
                  variant="outlined"
                  startIcon={<SaveOutlined />}
                  disabled={Boolean(activeJob)}
                  onClick={() => void persistMix().catch((c) => setError((c as Error).message))}
                >
                  立即保存
                </Button>
              )}
            </div>

            {Boolean(Object.keys(mix.singer_gains || {}).length || mix.singer_solo?.length) && (
              <Alert
                severity="info"
                sx={{ mb: 2 }}
                action={
                  <Button size="small" onClick={() => updateMix({ singer_gains: {}, singer_solo: [] })}>
                    重置角色音量
                  </Button>
                }
              >
                已启用按演唱角色独立音量控制，导出时将按歌词角色时段自动混音。
              </Alert>
            )}

            <Stack direction="row" spacing={1.5} sx={{ alignItems: "center", flexWrap: "wrap" }}>
              <Button
                variant="outlined"
                startIcon={previewJobId ? <CircularProgress size={16} /> : <GraphicEqRounded />}
                disabled={Boolean(previewJobId) || !Object.keys(mix.gains).length || Boolean(activeJob)}
                onClick={async () => {
                  setError("");
                  try {
                    if (
                      !(await preflight([{ id: "produce" }], {
                        label: "生成 20 秒变调混音试听",
                        assetId: asset.id,
                        revision: project.revision,
                      }))
                    ) {
                      return;
                    }
                    const saved = await persistMix();
                    const previewStart = time >= project.duration - 1 ? 0 : Math.max(0, time);
                    const job = await post<Job>(`/assets/${asset.id}/preview-mix`, {
                      revision: saved.revision,
                      mix,
                      start: previewStart,
                    });
                    setPreviewJobId(job.id);
                    setPreviewAssetId("");
                    onJob(job);
                  } catch (cause) {
                    setError((cause as Error).message);
                  }
                }}
              >
                {previewJobId ? "正在渲染 20 秒试听…" : `从 ${formatTime(time)} 渲染 20 秒变调试听`}
              </Button>
              <Chip
                size="small"
                variant="outlined"
                label={`${mix.key === 0 ? "原调" : `${mix.key > 0 ? "+" : ""}${mix.key} 半音`} · ${mix.tempo}× 速度`}
              />
            </Stack>

            {previewAssetId && (
              <audio
                className="mix-preview-audio"
                controls
                autoPlay
                src={mediaUrl(previewAssetId)}
                aria-label="变调与混音试听"
              />
            )}
          </section>

          <section className="panel production-panel">
            <Typography variant="h6">AI 伴奏分离与外部分轨</Typography>
            <Typography variant="body2" color="text.secondary" sx={{ mb: 2 }}>
              重新提取伴奏或男女声分轨不会覆盖原视频，完成后自动挂载到上方混音台。
            </Typography>

            <div className="option-grid">
              <TextField
                select
                size="small"
                label="分离目标"
                value={mode}
                onChange={(event) => {
                  const next = event.target.value as typeof mode;
                  setMode(next);
                  setModelId(next === "all" ? "vocal" : "gender");
                }}
              >
                <MenuItem value="all">伴奏 + 完整人声（消原唱常用）</MenuItem>
                <MenuItem value="male">拆分男声 / 女声（默认保留女声伴唱）</MenuItem>
                <MenuItem value="female">拆分男声 / 女声（默认保留男声伴唱）</MenuItem>
              </TextField>

              <TextField
                select
                size="small"
                label="分离引擎"
                value={modelId}
                onChange={(event) => setModelId(event.target.value as "vocal" | "gender")}
              >
                <MenuItem value="vocal" disabled={mode !== "all"}>
                  UVR MDX · 伴奏与人声
                </MenuItem>
                <MenuItem value="gender">BS-Roformer · 男女声分离</MenuItem>
              </TextField>

              <TextField
                select
                size="small"
                label="处理精度"
                value={quality}
                onChange={(event) => setQuality(event.target.value as "standard" | "quality")}
              >
                <MenuItem value="standard">标准速度</MenuItem>
                <MenuItem value="quality">精细重叠降噪（较慢）</MenuItem>
              </TextField>
            </div>

            <Stack direction="row" spacing={1.5} sx={{ mt: 2, alignItems: "center", flexWrap: "wrap" }}>
              <Button
                variant="contained"
                startIcon={<AutoFixHighRounded />}
                disabled={!info.can_separate || Boolean(busy) || Boolean(activeJob)}
                onClick={async () => {
                  setBusy("separate");
                  setError("");
                  try {
                    if (
                      !(await preflight([{ id: "separate", model_id: modelId }], {
                        label: "AI 音轨分离",
                        assetId: asset.id,
                        revision: project.revision,
                      }))
                    ) {
                      return;
                    }
                    if (dirtyRef.current) await persistMix();
                    const job = await post<Job>(`/assets/${asset.id}/separate`, {
                      mode,
                      quality,
                      model_id: modelId,
                    });
                    onJob(job);
                    setMessage("已加入分轨提取队列，完成后自动刷新音轨。");
                  } catch (cause) {
                    setError((cause as Error).message);
                  } finally {
                    setBusy("");
                  }
                }}
              >
                开始提取分轨
              </Button>
              {!info.can_separate && (
                <Typography variant="caption" color="text.secondary">
                  此工程未包含原始音轨，可从下方直接上传已有伴奏声部。
                </Typography>
              )}
              {info.inference && (
                <Typography variant="caption" color="text.secondary">
                  上次推理：{info.inference.device.toUpperCase()}
                </Typography>
              )}
            </Stack>

            <div className="divider-line" />

            <Typography variant="subtitle2" sx={{ mb: 1 }}>
              上传外部伴奏或乐器分轨
            </Typography>
            <Stack direction="row" spacing={1.5} sx={{ alignItems: "center", flexWrap: "wrap" }}>
              <TextField
                select
                size="small"
                label="声部类型"
                value={stemName}
                onChange={(event) => setStemName(event.target.value)}
                sx={{ minWidth: 160 }}
              >
                {EXTERNAL_STEMS.map(([value, label]) => (
                  <MenuItem key={value} value={value}>
                    {label}
                  </MenuItem>
                ))}
              </TextField>
              <Button
                variant="outlined"
                startIcon={<FileUploadOutlined />}
                disabled={Boolean(busy) || Boolean(activeJob)}
                onClick={() => stemInput.current?.click()}
              >
                上传音频文件
              </Button>
              <Typography variant="caption" color="text.secondary">
                请与原曲 0 秒对齐，支持 WAV / FLAC / MP3 / M4A
              </Typography>
              <input
                ref={stemInput}
                type="file"
                hidden
                accept="audio/*,.wav,.flac,.mp3,.m4a,.ogg,.opus"
                onChange={(event) => {
                  const selected = event.target.files?.[0];
                  event.target.value = "";
                  if (!selected) return;
                  void (async () => {
                    setBusy("stem");
                    setError("");
                    try {
                      if (dirtyRef.current) await persistMix();
                      const uploaded = await api<{ id: string }>("/uploads", {
                        method: "POST",
                        headers: {
                          "X-Filename": encodeURIComponent(selected.name),
                          "Content-Type": "application/octet-stream",
                        },
                        body: selected,
                      });
                      onJob(await post<Job>(`/assets/${asset.id}/stems`, { upload_id: uploaded.id, name: stemName }));
                      setMessage("外部分轨已上传，正在对齐导入。");
                    } catch (cause) {
                      setError((cause as Error).message);
                    } finally {
                      setBusy("");
                    }
                  })();
                }}
              />
            </Stack>
          </section>
        </Stack>

        <Stack spacing={2.5}>
          <section className="panel production-panel">
            <Typography variant="h6">定调与速度设置</Typography>
            <Typography variant="body2" color="text.secondary" sx={{ mb: 2 }}>
              修改后自动保存到工程，导出 MP4 / WAV 时同步变速变调并缩放字幕时间轴。
            </Typography>

            <Stack spacing={2.5}>
              <div>
                <Stack direction="row" sx={{ justifyContent: "space-between", alignItems: "center" }}>
                  <Typography variant="subtitle2">
                    升降调：{mix.key === 0 ? "0（原调）" : `${mix.key > 0 ? "+" : ""}${mix.key} 半音`}
                  </Typography>
                  <Stack direction="row" spacing={0.5}>
                    <Button size="small" onClick={() => updateMix({ key: Math.max(-12, mix.key - 1) })}>
                      降半音
                    </Button>
                    <Button size="small" disabled={mix.key === 0} onClick={() => updateMix({ key: 0 })}>
                      原调
                    </Button>
                    <Button size="small" onClick={() => updateMix({ key: Math.min(12, mix.key + 1) })}>
                      升半音
                    </Button>
                  </Stack>
                </Stack>
                <Slider
                  min={-12}
                  max={12}
                  step={1}
                  marks={[
                    { value: -6, label: "-6" },
                    { value: 0, label: "原调" },
                    { value: 6, label: "+6" },
                  ]}
                  value={mix.key}
                  valueLabelDisplay="auto"
                  aria-label="升降调半音"
                  onChange={(_, value) => updateMix({ key: value as number })}
                />
              </div>

              <div>
                <Stack direction="row" sx={{ justifyContent: "space-between", alignItems: "center" }}>
                  <Typography variant="subtitle2">歌曲速度：{mix.tempo.toFixed(2)}×</Typography>
                  <Button size="small" disabled={mix.tempo === 1} onClick={() => updateMix({ tempo: 1 })}>
                    恢复原速 1.0×
                  </Button>
                </Stack>
                <Slider
                  min={0.5}
                  max={1.5}
                  step={0.05}
                  marks={[
                    { value: 0.75, label: "0.75×" },
                    { value: 1, label: "1.0×" },
                    { value: 1.25, label: "1.25×" },
                  ]}
                  value={mix.tempo}
                  valueLabelDisplay="auto"
                  aria-label="速度倍率"
                  onChange={(_, value) => updateMix({ tempo: value as number })}
                />
              </div>

              <div className="option-grid">
                <TextField
                  select
                  size="small"
                  label="变调音质算法"
                  value={mix.quality}
                  onChange={(event) => updateMix({ quality: event.target.value as MixSettings["quality"] })}
                >
                  <MenuItem value="rubberband" disabled={!info.quality.rubberband}>
                    Rubber Band · 保持人声共振峰
                  </MenuItem>
                  <MenuItem value="standard">标准重采样</MenuItem>
                </TextField>
                <TextField
                  select
                  size="small"
                  label="导出采样率"
                  value={mix.sample_rate}
                  onChange={(event) => updateMix({ sample_rate: Number(event.target.value) as 44100 | 48000 })}
                >
                  <MenuItem value={48000}>48 kHz（视频 / DAW 推荐）</MenuItem>
                  <MenuItem value={44100}>44.1 kHz（纯音乐标准）</MenuItem>
                </TextField>
              </div>
            </Stack>
          </section>

          <section className="panel production-panel">
            <div className="section-heading">
              <div>
                <Typography variant="h6">排练段落标记与节拍器</Typography>
                <Typography variant="body2" color="text.secondary">
                  标记主歌、副歌、间奏位置，方便练唱快速跳转与 DAW 分轨定位。
                </Typography>
              </div>
              <Button
                size="small"
                variant="outlined"
                startIcon={<AddRounded />}
                sx={{ whiteSpace: "nowrap", flexShrink: 0 }}
                onClick={() =>
                  updateMix({
                    markers: [...mix.markers, { time: Math.round(time * 100) / 100, label: "副歌" }],
                  })
                }
              >
                在 {formatTime(time)} 添加标记
              </Button>
            </div>

            {mix.markers.length > 0 ? (
              <Stack spacing={1} sx={{ mb: 2 }}>
                {mix.markers.map((marker, index) => (
                  <Stack key={index} direction="row" spacing={1} sx={{ alignItems: "center" }}>
                    <TextField
                      size="small"
                      type="number"
                      label="秒数"
                      value={marker.time}
                      sx={{ width: 110 }}
                      slotProps={{ htmlInput: { min: 0, max: project.duration, step: 0.1 } }}
                      onChange={(event) => updateMarker(index, { time: Number(event.target.value) })}
                    />
                    <TextField
                      size="small"
                      label="段落名称"
                      placeholder="例如：前奏 / 主歌 / 副歌"
                      value={marker.label}
                      fullWidth
                      onChange={(event) => updateMarker(index, { label: event.target.value })}
                    />
                    <Tooltip title="跳到此段落试听">
                      <IconButton size="small" onClick={() => setSeek({ time: marker.time, key: Date.now() })}>
                        <PlayArrowRounded fontSize="small" />
                      </IconButton>
                    </Tooltip>
                    <Tooltip title="删除标记">
                      <IconButton
                        size="small"
                        onClick={() => updateMix({ markers: mix.markers.filter((_, i) => i !== index) })}
                      >
                        <DeleteOutlineRounded fontSize="small" />
                      </IconButton>
                    </Tooltip>
                  </Stack>
                ))}
              </Stack>
            ) : (
              <Typography variant="caption" color="text.secondary" sx={{ display: "block", mb: 2 }}>
                暂无段落标记。播放到副歌或间奏处点击右上角即可添加。
              </Typography>
            )}

            <details>
              <summary>
                节拍器轨选项（{mix.click ? "导出时混入节拍声" : "默认关闭"}）
              </summary>
              <div className="option-grid" style={{ marginTop: 14 }}>
                <TextField
                  select
                  size="small"
                  label="节拍来源"
                  value={mix.click_source || "fixed"}
                  onChange={(event) => updateMix({ click_source: event.target.value as "fixed" | "structure" })}
                >
                  <MenuItem value="fixed">手动固定 BPM</MenuItem>
                  <MenuItem value="structure">使用和弦页已分析的节拍结构</MenuItem>
                </TextField>
                <TextField
                  size="small"
                  type="number"
                  label="BPM（曲速）"
                  value={mix.bpm ?? ""}
                  slotProps={{ htmlInput: { min: 40, max: 240 } }}
                  onChange={(event) => updateMix({ bpm: event.target.value === "" ? null : Number(event.target.value) })}
                />
                <TextField
                  size="small"
                  type="number"
                  label="每小节拍数"
                  value={mix.beats_per_bar}
                  slotProps={{ htmlInput: { min: 2, max: 12 } }}
                  onChange={(event) => updateMix({ beats_per_bar: Number(event.target.value) })}
                />
                <TextField
                  size="small"
                  type="number"
                  label="起拍偏移（秒）"
                  value={mix.beat_offset}
                  slotProps={{ htmlInput: { min: 0, step: 0.01 } }}
                  onChange={(event) => updateMix({ beat_offset: Number(event.target.value) })}
                />
              </div>
              <FormControlLabel
                sx={{ mt: 1 }}
                label="在导出混音中加入节拍提示音（DAW 分轨包始终附带独立节拍轨）"
                control={<Checkbox checked={mix.click} onChange={(_, click) => updateMix({ click })} />}
              />
            </details>
          </section>
        </Stack>
      </div>
    </div>
  );
}
// #endregion

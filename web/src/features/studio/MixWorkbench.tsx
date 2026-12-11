import { useEffect, useRef, useState } from "react";
import {
  Alert,
  Button,
  Checkbox,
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
import { api, mediaUrl, post, put, uploadBinary } from "../../api";
import type { OperationRequest, Preflight } from "../../capabilities";
import { formatTime } from "../../lyrics";
import Player from "../../Player";
import type {
  Asset,
  Job,
  MixMarker,
  MixSettings,
  PlaybackClock,
  PracticeBookmark,
  Project,
  Settings,
} from "../../types";
import { rememberSong, songContext, type EditActions } from "../../workspace";
import RecordingReview from "./RecordingReview";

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
  const [reviewPlaying, setReviewPlaying] = useState(false);
  const [savingBookmarks, setSavingBookmarks] = useState(false);

  const hasTimedCues = project.cues.some((cue) => !cue.alignment?.estimated && cue.end > cue.start);
  const defaultSplitGender =
    Boolean(project.stems?.male || project.stems?.female) ||
    project.singer_mode === "gender" ||
    project.singer_mode === "voices" ||
    settings.singer_mode === "voices";
  const defaultSplitVoices = project.singer_mode === "voices" || settings.singer_mode === "voices";

  const [splitHarmony, setSplitHarmony] = useState(
    Boolean(project.stems?.harmony) ||
      project.cues.some((c) => /^\s*[(（]|^(?:和声|合音|伴唱)/i.test(c.tokens.map((t) => t.text).join(""))),
  );
  const [splitGender, setSplitGender] = useState(defaultSplitGender);
  const [splitVoices, setSplitVoices] = useState(defaultSplitVoices);
  const [highQualitySep, setHighQualitySep] = useState(false);
  const [stemName, setStemName] = useState("harmony");
  const [previewJobId, setPreviewJobId] = useState("");
  const [previewAssetId, setPreviewAssetId] = useState("");
  const [trackedJobId, setTrackedJobId] = useState("");
  const [readyPreset, setReadyPreset] = useState<PreparedPreset>();

  const stemInput = useRef<HTMLInputElement>(null);
  const clock = useRef<PlaybackClock>({ time: 0, playing: false, rate: 1 });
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
  const trackedJob = trackedJobId ? jobs.find((job) => job.id === trackedJobId) : undefined;
  const pendingJob =
    activeJob || (trackedJob && (trackedJob.status === "queued" || trackedJob.status === "running") ? trackedJob : undefined);

  const handleStemJob = (launched: Job) => {
    setTrackedJobId(launched.id);
    setMessage("");
    setError("");
    onJob(launched);
  };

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
    setTrackedJobId("");
    setMessage("");
    setError("");
    void loadProduction();
  }, [asset.id]);

  useEffect(() => {
    if (activeJob && ["separate", "stem"].includes(activeJob.operation || "") && !trackedJobId) {
      setTrackedJobId(activeJob.id);
    }
  }, [activeJob?.id, activeJob?.operation, trackedJobId]);

  useEffect(() => {
    if (!trackedJob || trackedJob.status === "queued" || trackedJob.status === "running") return;
    setTrackedJobId("");
    if (trackedJob.status === "failed" || trackedJob.status === "cancelled") {
      if (pendingPresetRef.current?.jobId === trackedJob.id) {
        pendingPresetRef.current = undefined;
      }
      setMessage("");
      setError(trackedJob.status === "cancelled" ? "分轨处理已取消。" : trackedJob.error || "分轨处理失败，请重试。");
    }
  }, [trackedJob?.id, trackedJob?.status]);

  useEffect(() => {
    if (!message) return;
    const timer = window.setTimeout(() => setMessage(""), 8000);
    return () => window.clearTimeout(timer);
  }, [message]);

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
        const hasVoiceRoles =
          freshProject.singer_mode === "voices" && Object.keys(freshProject.singers || {}).length > 0;
        setMessage(
          hasVoiceRoles
            ? "新分轨与多角色声线已就绪，展开男声/女声旁箭头即可单独调节各角色。"
            : "新分轨已就绪并挂载到混音台。",
        );
      }
    })();
  }, [jobs, asset.id]);

  // Watch 20-second master audition job completion.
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
    if (patch.tempo !== undefined && Number.isFinite(patch.tempo)) {
      rememberSong(asset.id, { rate: patch.tempo }, true);
    }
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

  const saveBookmarks = async (bookmarks: PracticeBookmark[]) => {
    if (savingBookmarks) return;
    setSavingBookmarks(true);
    setError("");
    try {
      if (dirtyRef.current) await persistMix();
      const saved = await put<Project>(`/assets/${asset.id}/edits`, {
        revision: latestRevisionRef.current,
        practice_bookmarks: bookmarks,
      });
      latestRevisionRef.current = saved.revision;
      onProjectChange(saved);
      setMessage("循环练习书签已保存。");
    } catch (cause) {
      setError((cause as Error).message);
    } finally {
      setSavingBookmarks(false);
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
        const needHarmony = ids.includes("harmony");
        const separateMode = ids.includes("female")
          ? "male"
          : ids.includes("male")
            ? "female"
            : needHarmony
              ? "harmony"
              : "all";
        const selectedModel = separateMode === "harmony" ? "karaoke" : separateMode === "all" ? "vocal" : "gender";
        const reqs: OperationRequest[] = [{ id: "separate", model_id: selectedModel }];
        if (needHarmony && selectedModel !== "karaoke") {
          reqs.push({ id: "separate", model_id: "karaoke" });
        }
        if (
          !(await preflight(reqs, {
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
          split_harmony: needHarmony,
        });
        pendingPresetRef.current = { jobId: job.id, ids, label };
        handleStemJob(job);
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
        <Typography color="text.secondary">正在加载伴奏与混音台…</Typography>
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
      {pendingJob && (
        <Alert severity="info" icon={<CircularProgress size={18} />} sx={{ mb: 2 }}>
          后台处理中：{pendingJob.stage || pendingJob.title}（播放试听不受影响）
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
            suspended={reviewPlaying}
            seek={seek}
            initialStems={info.stems}
            onPreparePreset={info.can_separate ? preparePreset : undefined}
            onTime={setTime}
            onClock={(value) => {
              clock.current = value;
            }}
            mixResetKey={mixResetKey}
            initialTime={time}
            mixRecipe={mix}
            onTrackMixChange={(gains, singer_gains, singer_solo) => updateMix({ gains, singer_gains, singer_solo })}
            onRateChange={(nextRate) => updateMix({ tempo: Math.round(nextRate * 100) / 100 })}
            onSavePractice={(bookmarks) => void saveBookmarks(bookmarks)}
            practiceSaving={savingBookmarks}
          />

          <section className="panel production-panel">
            <Typography variant="h6">AI 伴奏与分轨提取</Typography>
            <Typography variant="body2" color="text.secondary" sx={{ mb: 1.5 }}>
              从原片提取纯伴奏与人声分轨（不覆盖原视频），完成后自动挂载到上方混音台。
            </Typography>

            <Stack spacing={0.25}>
              <FormControlLabel
                control={
                  <Checkbox
                    size="small"
                    checked={splitHarmony}
                    disabled={Boolean(busy) || Boolean(activeJob)}
                    onChange={(e) => setSplitHarmony(e.target.checked)}
                  />
                }
                label="提取独立和声 / 伴唱轨（消去主唱时可保留伴唱和声）"
              />
              <FormControlLabel
                control={
                  <Checkbox
                    size="small"
                    checked={splitGender}
                    disabled={Boolean(busy) || Boolean(activeJob)}
                    onChange={(e) => setSplitGender(e.target.checked)}
                  />
                }
                label="拆分男声 / 女声分轨（对唱曲可单独静音其中一方）"
              />
              {splitGender && (
                <FormControlLabel
                  sx={{ pl: 3 }}
                  control={
                    <Checkbox
                      size="small"
                      checked={splitVoices && hasTimedCues}
                      disabled={!hasTimedCues || Boolean(busy) || Boolean(activeJob)}
                      onChange={(e) => setSplitVoices(e.target.checked)}
                    />
                  }
                  label={
                    hasTimedCues
                      ? "按歌词声纹进一步细分多名同性别演唱者"
                      : "按歌词细分多角色（需先在「歌词与打轴」完成时间轴）"
                  }
                />
              )}
            </Stack>

            <Stack direction="row" spacing={1.5} sx={{ mt: 1.75, alignItems: "center", flexWrap: "wrap" }}>
              <Button
                variant="contained"
                startIcon={<AutoFixHighRounded />}
                disabled={!info.can_separate || Boolean(busy) || Boolean(activeJob)}
                onClick={async () => {
                  setBusy("separate");
                  setError("");
                  try {
                    const willSplitVoices = splitGender && splitVoices && hasTimedCues;
                    const effectiveModelId = splitGender ? "gender" : splitHarmony ? "karaoke" : "vocal";
                    const reqs: OperationRequest[] = [{ id: "separate", model_id: effectiveModelId }];
                    if (splitHarmony && effectiveModelId !== "karaoke") {
                      reqs.push({ id: "separate", model_id: "karaoke" });
                    }
                    if (willSplitVoices) {
                      reqs.push({ id: "singers", model_id: "3dspeaker-timbre" });
                    }
                    if (
                      !(await preflight(reqs, {
                        label: willSplitVoices ? "AI 分轨与多角色声线拆分" : "AI 音轨分离",
                        assetId: asset.id,
                        revision: project.revision,
                      }))
                    ) {
                      return;
                    }
                    if (dirtyRef.current) await persistMix();
                    const job = await post<Job>(`/assets/${asset.id}/separate`, {
                      mode: "all",
                      quality: highQualitySep ? "quality" : "standard",
                      model_id: effectiveModelId,
                      split_voices: willSplitVoices,
                      split_harmony: splitHarmony,
                    });
                    handleStemJob(job);
                  } catch (cause) {
                    setError((cause as Error).message);
                  } finally {
                    setBusy("");
                  }
                }}
              >
                开始提取分轨
              </Button>
              {info.inference && (
                <Typography variant="caption" color="text.secondary">
                  上次推理：{info.inference.device.toUpperCase()}
                </Typography>
              )}
              {!info.can_separate && (
                <Typography variant="caption" color="text.secondary">
                  此工程未包含原始音轨，可在下方导入已有外部声部。
                </Typography>
              )}
            </Stack>

            <details style={{ marginTop: 14 }}>
              <summary>精细降噪与导入外部乐器分轨</summary>
              <Stack spacing={1.5} sx={{ mt: 1.5 }}>
                <FormControlLabel
                  control={
                    <Checkbox
                      size="small"
                      checked={highQualitySep}
                      disabled={Boolean(busy) || Boolean(activeJob)}
                      onChange={(e) => setHighQualitySep(e.target.checked)}
                    />
                  }
                  label="启用高重叠精细降噪提取（耗时更长，适合复杂混响曲目）"
                />
                <Stack direction="row" spacing={1.5} sx={{ alignItems: "center", flexWrap: "wrap" }}>
                  <TextField
                    select
                    size="small"
                    label="外部声部"
                    value={stemName}
                    onChange={(e) => setStemName(e.target.value)}
                    sx={{ minWidth: 150 }}
                  >
                    {EXTERNAL_STEMS.map(([value, label]) => (
                      <MenuItem key={value} value={value}>
                        {label}
                      </MenuItem>
                    ))}
                  </TextField>
                  <Button
                    size="small"
                    variant="outlined"
                    startIcon={<FileUploadOutlined />}
                    disabled={Boolean(busy) || Boolean(activeJob)}
                    onClick={() => stemInput.current?.click()}
                  >
                    上传与原曲 0 秒对齐的音频
                  </Button>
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
                          const uploaded = await uploadBinary<{ id: string }>(selected, selected.name);
                          handleStemJob(await post<Job>(`/assets/${asset.id}/stems`, { upload_id: uploaded.id, name: stemName }));
                        } catch (cause) {
                          setError((cause as Error).message);
                        } finally {
                          setBusy("");
                        }
                      })();
                    }}
                  />
                </Stack>
              </Stack>
            </details>
          </section>
        </Stack>

        <Stack spacing={2.5}>
          <section className="panel production-panel">
            <div className="section-heading">
              <div>
                <Typography variant="h6">升降调与速度</Typography>
                <Typography variant="body2" color="text.secondary">
                  播放器实时响应变调变速，自动保存并应用于成片导出。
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
                已启用按演唱角色独立音量，导出时按歌词角色时段自动混音。
              </Alert>
            )}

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

              <Stack direction="row" spacing={1.5} sx={{ alignItems: "center", flexWrap: "wrap", pt: 0.5 }}>
                <Button
                  size="small"
                  variant="outlined"
                  startIcon={previewJobId ? <CircularProgress size={15} /> : <GraphicEqRounded />}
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
                  {previewJobId ? "正在渲染试听…" : `渲染 ${formatTime(time)} 起 20 秒导出级试听`}
                </Button>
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
            </Stack>
          </section>

          <section className="panel production-panel">
            <div className="section-heading">
              <div>
                <Typography variant="h6">排练标记与跟唱录音</Typography>
                <Typography variant="body2" color="text.secondary">
                  标记主歌、副歌方便一键跳转，也可录制清唱对比原曲音准。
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
                在 {formatTime(time)} 加标记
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
                      sx={{ width: 105 }}
                      slotProps={{ htmlInput: { min: 0, max: project.duration, step: 0.1 } }}
                      onChange={(e) => updateMarker(index, { time: Number(e.target.value) })}
                    />
                    <TextField
                      size="small"
                      label="段落名称"
                      placeholder="前奏 / 主歌 / 副歌"
                      value={marker.label}
                      fullWidth
                      onChange={(e) => updateMarker(index, { label: e.target.value })}
                    />
                    <Tooltip title="跳到此段落播放">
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
                暂无段落标记。配合左侧播放器的「设 A 起点 / 设 B 终点」即可循环攻克难点段落。
              </Typography>
            )}

            <details>
              <summary>麦克风跟唱录音与音高曲线对比</summary>
              <RecordingReview
                embedded
                asset={asset}
                project={project}
                jobs={jobs}
                onJob={onJob}
                clock={clock}
                onReplay={setReviewPlaying}
              />
            </details>
          </section>
        </Stack>
      </div>
    </div>
  );
}
// #endregion

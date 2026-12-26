import { useEffect, useState } from "react";
import { Alert, Button, LinearProgress, Slider, Stack, Typography } from "@mui/material";
import { VolumeOffRounded, VolumeUpRounded } from "@mui/icons-material";
import { api, post } from "../../api";
import type { Preflight } from "../../capabilities";
import { singerName } from "../../lyrics";
import { trackPresets } from "../../trackAudio";
import type { Asset, Job, MixSettings, ProductionInfo } from "../../types";
import CountInControls, { DEFAULT_COUNT_IN, prepareCountIn } from "../CountInControls";

interface Props {
  project: Asset;
  disabled: boolean;
  preflight?: Preflight;
  onSubmit: (job: Job) => void;
}

export function toggleStem(gains: MixSettings["gains"], id: string, gain = 0) {
  const next = { ...gains };
  if (id in next) {
    delete next[id];
    return next;
  }
  if (id === "source" || id === "processed") return { [id]: gain };
  delete next.source;
  delete next.processed;
  if (id === "vocals") {
    delete next.male;
    delete next.female;
  }
  if (id === "male" || id === "female") delete next.vocals;
  return { ...next, [id]: gain };
}

export default function CastExport({ project, disabled, preflight, onSubmit }: Props) {
  const [info, setInfo] = useState<ProductionInfo>();
  const [mix, setMix] = useState<MixSettings>();
  const [countInDraft, setCountInDraft] = useState(DEFAULT_COUNT_IN);
  const [retry, setRetry] = useState(0);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    let active = true;
    setError("");
    setInfo(undefined);
    void api<ProductionInfo>(`/assets/${project.id}/production`).then(result => {
      if (!active) return;
      const stems = result.stems.filter(stem => stem.available);
      const gains = Object.fromEntries(Object.entries(result.mix_defaults.gains)
        .filter(([id]) => stems.some(stem => stem.id === id)));
      setInfo({ ...result, stems });
      setMix({ ...result.mix_defaults, gains });
    }).catch(cause => {
      if (active) setError(cause.message);
    });
    return () => { active = false; };
  }, [project.id, project.edited_at, retry]);

  const problem = error && (
    <Alert severity="error" action={<Button color="inherit" onClick={() => setRetry(retry + 1)}>重新加载</Button>}>
      {error}
    </Alert>
  );
  if (!info || !mix) return problem || <LinearProgress aria-label="正在读取工程音轨" />;
  const locked = disabled || busy;
  const ids = info.stems.map(stem => stem.id);
  const singers = info.singer_ids ?? [];
  const burn = (info.cue_count ?? project.cue_count ?? 0) > 0;
  const hasTracks = Object.keys(mix.gains).length > 0;
  const countIn = prepareCountIn(countInDraft, info.bpm, mix);
  const submit = async () => {
    setBusy(true);
    setError("");
    try {
      const context = { label: "现场导出 MP4", assetId: project.id, revision: info.revision };
      if (preflight && !(await preflight([{ id: "produce" }], context))) return;
      const job = await post<Job>(`/assets/${project.id}/produce`, {
        format: "video", revision: info.revision, burn_subtitles: burn,
        ...(countIn.value && { count_in: countIn.value }),
        mix: {
          key: mix.key, tempo: mix.tempo, gains: mix.gains,
          singer_gains: mix.singer_gains, singer_solo: mix.singer_solo,
          sample_rate: mix.sample_rate, quality: info.quality.rubberband ? mix.quality : "standard",
        },
      });
      onSubmit(job);
    } catch (cause) {
      setError((cause as Error).message);
    } finally {
      setBusy(false);
    }
  };

  const muteButton = (id: string, label: string, muted: boolean, toggle: () => void) => (
    <Button key={id} size="small" disabled={locked} variant={muted ? "outlined" : "contained"}
      color={muted ? "inherit" : "primary"} aria-label={`静音 ${label}`} aria-pressed={muted} onClick={toggle}
      startIcon={muted ? <VolumeOffRounded /> : <VolumeUpRounded />}>
      {label}
    </Button>
  );

  return (
    <Stack spacing={1.5} className="cast-export">
      <Typography variant="body2" color="text.secondary">
        {burn ? "将歌词烧录到 MP4" : "工程暂无歌词，将导出无字幕 MP4"} · 仅应用于本次导出
      </Typography>
      <div className="cast-sliders">
        <div>
          <Typography variant="subtitle2">升降调 · {mix.key ? `${mix.key > 0 ? "+" : ""}${mix.key} 半音` : "原调"}</Typography>
          <Slider size="small" aria-label="升降调（半音）" disabled={locked} min={-12} max={12} step={1}
            value={mix.key} onChange={(_, key) => setMix({ ...mix, key: Number(key) })} />
        </div>
        <div>
          <Typography variant="subtitle2">速度 · {mix.tempo}×</Typography>
          <Slider size="small" aria-label="速度倍率" disabled={locked} min={0.5} max={1.5} step={0.01}
            value={mix.tempo} onChange={(_, tempo) => setMix({ ...mix, tempo: Number(tempo) })} />
        </div>
      </div>
      <Stack direction="row" sx={{ gap: 0.5, flexWrap: "wrap" }}>
        {trackPresets.filter(preset => preset.ids.every(id => ids.includes(id))).map(preset => (
          <Button key={preset.label} size="small" disabled={locked} onClick={() => setMix({
            ...mix, gains: Object.fromEntries(preset.ids.map(id => [id, 0])), singer_gains: {}, singer_solo: [],
          })}>{preset.label}</Button>
        ))}
      </Stack>
      <Typography variant="subtitle2">音轨 · 点击切换静音</Typography>
      <Stack direction="row" sx={{ gap: 1, flexWrap: "wrap" }}>
        {info.stems.map(({ id, label }) => muteButton(id, label, !(id in mix.gains), () =>
          setMix({ ...mix, gains: toggleStem(mix.gains, id, info.mix_defaults.gains[id]) })))}
      </Stack>
      {["male", "female"].map(role => {
        const group = singers.filter(id => (info.stem_by_singer?.[id] ?? id.split("-")[0]) === role);
        if (!(role in mix.gains) || group.length < 2) return null;
        const solo = mix.singer_solo?.filter(id => group.includes(id)) ?? [];
        return <Stack key={role} direction="row" sx={{ gap: 1, flexWrap: "wrap" }}>
          {group.map(id => {
            const muted = mix.singer_gains?.[id] === 0 || (solo.length > 0 && !solo.includes(id));
            return muteButton(id, singerName(id, project.singers, singers), muted, () => {
              const gains = { ...mix.singer_gains };
              if (solo.length) for (const other of group) if (!solo.includes(other)) gains[other] = 0;
              gains[id] = muted ? info.mix_defaults.singer_gains?.[id] || 1 : 0;
              setMix({ ...mix, singer_gains: gains, singer_solo: mix.singer_solo?.filter(name => !group.includes(name)) });
            });
          })}
        </Stack>;
      })}
      <CountInControls settings={countIn} onChange={setCountInDraft} disabled={locked} />
      {!hasTracks && <Alert severity="warning">请至少开启一条音轨。</Alert>}
      {problem}
      <Button variant="contained" disabled={locked || !hasTracks || !!countIn.error} onClick={submit}>
        {busy ? "正在提交…" : "导出 MP4 并选中"}
      </Button>
    </Stack>
  );
}

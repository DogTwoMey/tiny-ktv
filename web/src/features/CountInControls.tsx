import {
  Checkbox, FormControlLabel, MenuItem, Stack, TextField, ToggleButton, ToggleButtonGroup, Typography,
} from "@mui/material";
import { BEAT_UNITS, type BeatUnit, type ExportCountIn, type MixSettings } from "../types";

interface Draft {
  mode: "off" | ExportCountIn["mode"];
  bpm?: string;
  bars: string;
  extra: string;
  metronome: boolean;
  beats: string;
  unit: BeatUnit;
  seconds: string;
}

export const DEFAULT_COUNT_IN: Draft = {
  mode: "off", bars: "1", extra: "0", beats: "4", unit: 4, metronome: true, seconds: "3",
};

export function prepareCountIn(draft: Draft, songBpm: number | null | undefined, mix: MixSettings) {
  const { mode, unit } = draft;
  const bpm = draft.bpm ?? songBpm ?? mix.bpm ?? "";
  let value: ExportCountIn | undefined;
  let error: { field: keyof Draft; message: string } | undefined;
  let summary = "";
  if (mode === "bars") {
    const bars = Number(draft.bars), beats = Number(draft.beats), extra = Number(draft.extra);
    const total = bars * beats + extra;
    const seconds = total * (240 / (Number(bpm) * mix.tempo * unit));
    if (!(Number(bpm) >= 40 && Number(bpm) <= 240)) {
      error = { field: "bpm", message: "请输入 40–240 的原曲 BPM，或先用 AI 为歌词打点。" };
    } else if (!Number.isInteger(beats) || beats < 1 || beats > 12) {
      error = { field: "beats", message: "每小节拍数应为 1–12 的整数。" };
    } else if (!draft.bars || !Number.isInteger(bars) || bars < 0 || bars > 16) {
      error = { field: "bars", message: "预备小节数应为 0–16 的整数。" };
    } else if (!draft.extra || !Number.isInteger(extra) || extra < 0 || extra >= beats) {
      error = { field: "extra", message: `追加拍数应为小于 ${beats} 的非负整数。` };
    } else if (!total) {
      error = { field: "extra", message: "预备拍至少需要 1 拍。" };
    } else if (!(seconds > 0 && seconds <= 60)) {
      error = { field: "bars", message: "预备时间最长 60 秒，请减少小节数或拍数。" };
    } else {
      value = { mode, bpm: Number(bpm), bars, beats_per_bar: beats, beat_unit: unit, metronome: draft.metronome };
      if (extra) value.extra_beats = extra;
      const source = draft.bpm !== undefined ? "手动输入" : songBpm != null ? "AI 歌词打点" : "混音设置";
      summary = `共 ${total} 拍，预备 ${seconds.toFixed(2)} 秒 · ${beats}/${unit} 拍 · ${mix.tempo}× 速度 · 四分音符 BPM 来自${source}`;
    }
  } else if (mode === "seconds") {
    const seconds = Number(draft.seconds);
    if (!(seconds >= 0.1 && seconds <= 60)) {
      error = { field: "seconds", message: "准备时间应为 0.1–60 秒。" };
    } else {
      value = { mode, seconds };
      summary = `歌曲开始前静音 ${seconds} 秒，时长不随速度变化。`;
    }
  }
  return { draft, bpm, value, summary, error };
}

export default function CountInControls({ settings, onChange, disabled }: {
  settings: ReturnType<typeof prepareCountIn>;
  onChange: (draft: Draft) => void;
  disabled: boolean;
}) {
  const { draft, bpm, summary, error } = settings;
  const patch = (changes: Partial<Draft>) => onChange({ ...draft, ...changes });
  const numberField = (field: "bpm" | "bars" | "extra" | "beats" | "seconds", label: string, min: number, max: number) => (
    <TextField size="small" type="number" label={label} disabled={disabled} error={error?.field === field}
      value={field === "bpm" ? bpm : draft[field]} onChange={e => patch({ [field]: e.target.value })}
      slotProps={{ htmlInput: { min, max, step: field === "bpm" || field === "seconds" ? "any" : 1 } }} />
  );
  return (
    <Stack spacing={1.5}>
      <Stack direction="row" sx={{ alignItems: "center", gap: 1.5, flexWrap: "wrap" }}>
        <Typography variant="subtitle2">预备拍</Typography>
        <ToggleButtonGroup size="small" exclusive color="primary" aria-label="预备拍" disabled={disabled}
          value={draft.mode} onChange={(_, mode) => { if (mode) patch({ mode }); }}>
          <ToggleButton value="off">不添加</ToggleButton>
          <ToggleButton value="bars">按小节</ToggleButton>
          <ToggleButton value="seconds">按秒</ToggleButton>
        </ToggleButtonGroup>
        {draft.mode === "seconds" && numberField("seconds", "准备时间（秒）", 0.1, 60)}
      </Stack>
      {draft.mode === "bars" && (
        <Stack spacing={1}>
          <div className="option-grid" style={{ gridTemplateColumns: "repeat(auto-fit, minmax(min(100%, 112px), 1fr))" }}>
            {numberField("bpm", "原曲 BPM", 40, 240)}
            {numberField("beats", "每小节拍数", 1, 12)}
            <TextField size="small" select label="拍号分母" disabled={disabled} value={draft.unit}
              onChange={e => patch({ unit: Number(e.target.value) as BeatUnit })}>
              {BEAT_UNITS.map(unit => <MenuItem key={unit} value={unit}>{unit} 分音符</MenuItem>)}
            </TextField>
            {numberField("bars", "预备小节数", 0, 16)}
            {numberField("extra", "追加拍数", 0, Math.max(0, Number(draft.beats) - 1))}
          </div>
          <Stack direction="row" sx={{ alignItems: "center", flexWrap: "wrap" }}>
            <FormControlLabel label="使用内置节拍器数拍" control={
              <Checkbox size="small" disabled={disabled} checked={draft.metronome}
                onChange={(_, metronome) => patch({ metronome })} />
            } />
            <Typography variant="body2" color="text.secondary">
              {draft.metronome ? "仅在预备段数拍" : "预备段静音"}，MP4 显示拍数。
            </Typography>
          </Stack>
        </Stack>
      )}
      {draft.mode !== "off" && (
        <Typography variant="body2" role="status" color={error ? "error" : "text.secondary"}>
          {error?.message || summary}
        </Typography>
      )}
    </Stack>
  );
}

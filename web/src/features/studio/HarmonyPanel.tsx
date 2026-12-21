import { useEffect, useMemo, useRef, useState, type CSSProperties } from "react";
import { useVirtualizer } from "@tanstack/react-virtual";
import {
  Alert,
  Button,
  Checkbox,
  Chip,
  CircularProgress,
  Dialog,
  DialogActions,
  DialogContent,
  DialogContentText,
  DialogTitle,
  FormControlLabel,
  MenuItem,
  Slider,
  Stack,
  Switch,
  TextField,
  Typography,
} from "@mui/material";
import { api, downloadSongAnalysis, post, readToken, saveBlob } from "../../api";
import type { Preflight } from "../../capabilities";
import { activeCues, alignedReferenceCues, cueText, formatTime, lyricCoverage, lyricHighlightColor, singerLabel } from "../../lyrics";
import {
  SONG_HARMONY_MIN_CONFIDENCE,
  activeSegmentIndex,
  barMeterLabel,
  chordLabel,
  chordNotes,
  chordRoman,
  effectiveStructure,
  localHarmonyKey,
  noteNames,
  sharedChordCharacters,
  songHarmonyMidi,
  type ChordCandidate,
  type MeterSection,
  type SongHarmony,
  type StructureCorrection,
} from "../../musicTheory";
import type { Asset, Cue, Job, Project, WorkspaceTask } from "../../types";
import Waveform from "../../Waveform";
import { nextReviewIndex, rememberSong, rememberView, songView, type EditActions } from "../../workspace";
import {
  adoptChord,
  chordPro,
  displayChord,
  editChord,
  extensions,
  guitarShape,
  harmonyDifferences,
  leadSheetBars,
  leadSheetPrint,
  leadSheetSvg,
} from "./harmonySheet";

// #region Types & Helpers
type Segment = SongHarmony["segments"][number];

interface StructureDraft {
  beats: string;
  meters: string;
  keys: string;
}

interface Result {
  analysis: SongHarmony | null;
  analyses: Record<string, { analysis: SongHarmony; source_changed: boolean; same_source: boolean; fingerprint?: string }>;
  current_model: string | null;
  revision: string;
  source_changed: boolean;
  job_id?: string;
  models?: Record<string, { label: string; ready: boolean; order?: number; capabilities?: string[] }>;
}

interface Props {
  asset: Asset;
  project: Project;
  initialTask?: WorkspaceTask;
  jobs: Job[];
  onJob: (job: Job) => void;
  onDirty: (dirty: boolean) => void;
  onSaved?: () => void;
  onActions?: (actions: EditActions) => void;
  onSettings?: (model: string) => void;
  preflight?: Preflight;
}

const qualities: [string, string][] = [
  ["maj", "大三和弦"],
  ["min", "小三和弦"],
  ["7", "属七和弦"],
  ["maj7", "大七和弦"],
  ["min7", "小七和弦"],
  ["dim", "减三和弦"],
  ["sus2", "挂二和弦"],
  ["sus4", "挂四和弦"],
  ["other", "模型扩展和弦"],
  ["N", "未确定 / 无和弦"],
];

function inferReferenceKey(
  analysis?: SongHarmony,
  bars?: { start: number; end: number; key?: SongHarmony["key"] }[],
): SongHarmony["key"] {
  if (!analysis) return null;
  if (analysis.key) return analysis.key;
  const keyWeights = new Map<string, { root: number; mode: "major" | "minor"; weight: number }>();
  for (const bar of bars || []) {
    if (!bar.key) continue;
    const id = `${bar.key.root}:${bar.key.mode}`;
    const prev = keyWeights.get(id);
    const span = Math.max(0.1, bar.end - bar.start);
    keyWeights.set(id, { root: bar.key.root, mode: bar.key.mode, weight: (prev?.weight || 0) + span });
  }
  if (keyWeights.size > 0) {
    const best = [...keyWeights.values()].sort((a, b) => b.weight - a.weight)[0];
    return { root: best.root, mode: best.mode, confidence: 0.75, reviewed: false };
  }
  const pc = new Float64Array(12);
  for (const seg of analysis.segments) {
    if (seg.root === null || seg.quality === "N") continue;
    const dur = Math.max(0.05, seg.end - seg.start);
    const intervals = seg.pitches?.length
      ? seg.pitches.map((p) => (p - seg.root! + 12) % 12)
      : seg.quality.startsWith("min")
        ? [0, 3, 7]
        : [0, 4, 7];
    for (const iv of intervals) pc[(seg.root + iv) % 12] += dur;
  }
  const total = pc.reduce((a, b) => a + b, 0);
  if (total <= 0) return null;
  const majScale = [0, 2, 4, 5, 7, 9, 11];
  const minScale = [0, 2, 3, 5, 7, 8, 10];
  let bestScore = -1;
  let bestKey: SongHarmony["key"] = null;
  for (let root = 0; root < 12; root++) {
    const majScore = majScale.reduce((s, iv) => s + pc[(root + iv) % 12], 0) + pc[root] * 0.35;
    if (majScore > bestScore) {
      bestScore = majScore;
      bestKey = { root, mode: "major", confidence: 0.65, reviewed: false };
    }
    const minScore = minScale.reduce((s, iv) => s + pc[(root + iv) % 12], 0) + pc[root] * 0.35;
    if (minScore > bestScore) {
      bestScore = minScore;
      bestKey = { root, mode: "minor", confidence: 0.65, reviewed: false };
    }
  }
  return bestKey;
}
// #endregion

// #region Subcomponents
function LyricLine({ cue, time }: { cue: Cue; time: number }) {
  if (!cue.words?.length) return <>{cueText(cue)}</>;
  return (
    <>
      {cue.words.map((word, index) => (
        <span key={index} className={word.start <= time && time < word.end ? "harmony-word-active" : ""}>
          {word.text}
        </span>
      ))}
    </>
  );
}

function CoveredLyrics({
  cues,
  start,
  end,
  project,
  activeCue,
}: {
  cues: Cue[];
  start: number;
  end: number;
  project: Project;
  activeCue?: Cue;
}) {
  return (
    <>
      {cues.map((cue, index) => (
        <span
          key={`${cue.start}-${index}`}
          className={`harmony-covered-line ${cue === activeCue ? "playing" : ""}`}
          style={{ "--lyric-color": lyricHighlightColor(cue, project) } as CSSProperties}
          title={cue.words?.length ? undefined : "此行只有行级对齐，着色范围按时间比例估计"}
        >
          {lyricCoverage(cue, start, end).map((part, partIndex) => (
            <span key={partIndex} className={part.covered ? "harmony-covered-part" : undefined}>
              {part.text}
            </span>
          ))}
        </span>
      ))}
    </>
  );
}

function Chroma({
  analysis,
  time,
  onSeek,
  concealed,
}: {
  analysis: SongHarmony;
  time: number;
  onSeek: (time: number) => void;
  concealed: boolean;
}) {
  const canvas = useRef<HTMLCanvasElement>(null);
  useEffect(() => {
    const surface = canvas.current;
    const chroma = surface?.parentElement;
    const scroll = chroma?.closest<HTMLElement>(".harmony-timeline-scroll");
    const context = surface?.getContext("2d");
    if (!surface || !chroma || !scroll || !context) return;
    let pending = 0;
    const draw = () => {
      pending = 0;
      const scrollBounds = scroll.getBoundingClientRect();
      const chromaBounds = chroma.getBoundingClientRect();
      const start = Math.max(0, scrollBounds.left - chromaBounds.left);
      const end = Math.min(chromaBounds.width, scrollBounds.right - chromaBounds.left);
      const width = Math.max(0, end - start);
      if (!width) return;
      const ratio = window.devicePixelRatio || 1;
      const pixelWidth = Math.ceil(width * ratio);
      const pixelHeight = Math.ceil(120 * ratio);
      surface.style.left = `${start}px`;
      surface.style.width = `${width}px`;
      if (surface.width !== pixelWidth) surface.width = pixelWidth;
      if (surface.height !== pixelHeight) surface.height = pixelHeight;
      context.clearRect(0, 0, pixelWidth, pixelHeight);
      if (concealed) return;
      const scale = (chromaBounds.width / analysis.duration) * ratio;
      const offset = start * ratio;
      const rowHeight = Math.ceil(pixelHeight / 12);
      const paint = (left: number, span: number, values: ArrayLike<number>, count = 1) => {
        for (let pitch = 0; pitch < 12; pitch++) {
          const value = values[pitch] / count;
          context.fillStyle = `hsl(${195 - value * 45} 45% ${12 + value * 65}%)`;
          context.fillRect(left, Math.floor(((11 - pitch) * pixelHeight) / 12), span, rowHeight);
        }
      };
      const spacing =
        analysis.chroma.length > 1 ? analysis.chroma[1].time - analysis.chroma[0].time : analysis.duration;
      if (spacing * scale < 1) {
        const totals = new Float32Array(pixelWidth * 12);
        const counts = new Uint16Array(pixelWidth);
        analysis.chroma.forEach((frame) => {
          const pixel = Math.floor(frame.time * scale - offset);
          if (pixel < 0 || pixel >= pixelWidth) return;
          counts[pixel]++;
          frame.values.forEach((value, pitch) => {
            totals[pixel * 12 + pitch] += value;
          });
        });
        counts.forEach((count, pixel) => {
          if (count) paint(pixel, 1, totals.subarray(pixel * 12, pixel * 12 + 12), count);
        });
      } else {
        analysis.chroma.forEach((frame, index) => {
          const next = analysis.chroma[index + 1]?.time ?? analysis.duration;
          const left = Math.floor(frame.time * scale - offset);
          const right = Math.ceil(next * scale - offset);
          if (right > 0 && left < pixelWidth) paint(left, Math.max(1, right - left), frame.values);
        });
      }
    };
    const schedule = () => {
      if (!pending) pending = requestAnimationFrame(draw);
    };
    const observer = new ResizeObserver(schedule);
    observer.observe(scroll);
    observer.observe(chroma);
    scroll.addEventListener("scroll", schedule, { passive: true });
    window.addEventListener("resize", schedule);
    schedule();
    return () => {
      cancelAnimationFrame(pending);
      observer.disconnect();
      scroll.removeEventListener("scroll", schedule);
      window.removeEventListener("resize", schedule);
    };
  }, [analysis, concealed]);

  return (
    <div className="song-chroma-row">
      <div className="chroma-labels" aria-hidden="true">
        {[...noteNames].reverse().map((note) => (
          <span key={note}>{concealed ? "·" : note}</span>
        ))}
      </div>
      <div
        className="song-chroma"
        role="slider"
        aria-label="音级能量时间定位"
        tabIndex={0}
        aria-valuemin={0}
        aria-valuemax={analysis.duration}
        aria-valuenow={Math.min(time, analysis.duration)}
        onPointerDown={(event) => {
          const bounds = event.currentTarget.getBoundingClientRect();
          onSeek(Math.max(0, Math.min(analysis.duration, ((event.clientX - bounds.left) / bounds.width) * analysis.duration)));
        }}
        onKeyDown={(event) => {
          const target =
            event.key === "ArrowRight"
              ? time + 1
              : event.key === "ArrowLeft"
                ? time - 1
                : event.key === "Home"
                  ? 0
                  : event.key === "End"
                    ? analysis.duration
                    : null;
          if (target !== null) {
            event.preventDefault();
            onSeek(Math.max(0, Math.min(analysis.duration, target)));
          }
        }}
      >
        <canvas ref={canvas} role="img" aria-label={concealed ? "听辨中，音级提示已隐藏" : "十二音级随时间的能量，亮色表示较强"} />
        {concealed && <span className="chroma-hidden">先听原曲，再查看音级与和弦</span>}
        <i className="harmony-playhead" style={{ left: `${(time / analysis.duration) * 100}%` }} />
      </div>
    </div>
  );
}

function ChordLearning({
  chord,
  transpose,
  capo,
  onTranspose,
  onCapo,
}: {
  chord: ChordCandidate;
  transpose: number;
  capo: number;
  onTranspose: (v: number) => void;
  onCapo: (v: number) => void;
}) {
  let sound = chord;
  let shapeChord = chord;
  let error = "";
  try {
    sound = displayChord(chord, transpose);
    shapeChord = displayChord(chord, transpose - capo);
  } catch (cause) {
    error = (cause as Error).message;
  }
  let shape: (number | null)[] | null = null;
  try {
    if (!error) shape = guitarShape(shapeChord);
  } catch (cause) {
    error = (cause as Error).message;
  }
  const notes = chordNotes(sound);
  const shapeNotes = chordNotes(shapeChord);
  return (
    <details style={{ marginTop: 16 }}>
      <summary>显示移调与乐器组成音</summary>
      <Stack spacing={2} sx={{ mt: 2 }}>
        <Stack direction="row" sx={{ gap: 2, flexWrap: "wrap" }}>
          <TextField
            label="显示移调（半音）"
            type="number"
            size="small"
            value={transpose}
            slotProps={{ htmlInput: { min: -12, max: 12, step: 1 } }}
            onChange={(e) => {
              const n = Number(e.target.value);
              if (Number.isInteger(n) && Math.abs(n) <= 12) onTranspose(n);
            }}
          />
          <TextField
            label="Capo 品位"
            type="number"
            size="small"
            value={capo}
            slotProps={{ htmlInput: { min: 0, max: 12, step: 1 } }}
            onChange={(e) => {
              const n = Number(e.target.value);
              if (Number.isInteger(n) && n >= 0 && n <= 12) onCapo(n);
            }}
          />
        </Stack>
        {error ? (
          <Alert severity="warning">{error}</Alert>
        ) : (
          <>
            <Typography>
              原曲和弦 {chordLabel(chord)} · 显示实际和弦 {chordLabel(sound)} · Capo {capo} 按法 {chordLabel(shapeChord)}
            </Typography>
            <Typography>
              钢琴组成音：{notes.map((n) => `${noteNames[n % 12]}${Math.floor(n / 12) - 1}`).join(" · ") || "未确定"}
            </Typography>
            <Stack direction="row" sx={{ gap: 0.5, flexWrap: "wrap" }} aria-label="钢琴十二音级">
              {noteNames.map((name, i) => (
                <span
                  key={name}
                  style={{
                    padding: "12px 8px",
                    border: "1px solid currentColor",
                    fontWeight: notes.some((n) => n % 12 === i) ? 700 : 400,
                    background: notes.some((n) => n % 12 === i) ? "rgba(78,156,131,.25)" : undefined,
                  }}
                >
                  {name}
                  {notes.some((n) => n % 12 === i) ? " ●" : ""}
                </span>
              ))}
            </Stack>
            <Typography>
              标准调弦 E A D G B E · 六弦 → 一弦：
              {shape
                ? shape.map((f) => (f === null ? "×" : String(f))).join(" · ")
                : `指型表暂无 ${chordLabel(shapeChord)}，可按组成音 ${
                    shapeNotes.map((n) => noteNames[n % 12]).join(" · ") || "听审"
                  } 选用指法。`}
            </Typography>
          </>
        )}
        <Typography variant="caption">
          显示移调用于谱面与乐器学习；原曲、已保存分析和试听音高保持原调。Capo 按法加品位后对应显示实际和弦。
        </Typography>
      </Stack>
    </details>
  );
}

function StructureEditor({
  analysis,
  assetId,
  revision,
  disabled,
  draft,
  onDraft,
  onApply,
}: {
  analysis: SongHarmony;
  assetId: string;
  revision: string;
  disabled: boolean;
  draft?: StructureDraft;
  onDraft: (draft?: StructureDraft) => void;
  onApply: (value: StructureCorrection) => void | Promise<unknown>;
}) {
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const timeline = effectiveStructure(analysis);
  if (!timeline) return null;
  const value = draft || {
    beats: timeline.beats.join("\n"),
    meters: (timeline.meter_sections || []).map((s) => `${s.start} ${s.numerator}`).join("\n"),
    keys: (analysis.structure_correction?.local_keys || []).map((k) => `${k.start} ${k.end} ${k.key.root} ${k.key.mode}`).join("\n"),
  };
  const rows = (text: string) =>
    text.trim()
      ? text
          .split(/\n+/)
          .filter((line) => line.trim())
          .map((line) => (line.includes("\t") ? line.split("\t") : line.trim().split(/\s+/)))
      : [];
  const meters = rows(value.meters);
  const keys = rows(value.keys);
  const updateRows = (field: "meters" | "keys", updated: string[][]) =>
    onDraft({ ...value, [field]: updated.map((row) => row.join("\t")).join("\n") });
  const updateCell = (field: "meters" | "keys", index: number, cell: number, text: string) =>
    updateRows(
      field,
      rows(value[field]).map((row, i) => (i === index ? row.map((item, j) => (j === cell ? text : item)) : row)),
    );
  const apply = async (confirmed: boolean) => {
    setBusy(true);
    setError("");
    try {
      const nextMeters = rows(value.meters);
      const nextKeys = rows(value.keys);
      if (
        !value.beats.trim() ||
        nextMeters.some((r) => r.length !== 2 || r.some((cell) => !cell.trim())) ||
        nextKeys.some((r) => r.length !== 4 || r.some((cell) => !cell.trim()))
      ) {
        throw new Error("请完整填写拍点与各行字段。");
      }
      const correction = {
        version: 1,
        revision: analysis.structure_correction?.revision || 1,
        beats: value.beats.trim().split(/\s+/).map(Number),
        meter_sections: nextMeters.map((r) => ({ start: Number(r[0]), numerator: Number(r[1]), denominator: 4 })),
        local_keys: nextKeys.map((r) => ({
          start: Number(r[0]),
          end: Number(r[1]),
          key: { root: Number(r[2]), mode: r[3], confidence: 1, reviewed: true },
        })),
        confirmed,
      };
      const result = await post<StructureCorrection>(`/assets/${assetId}/harmony/structure/preview`, {
        revision,
        analysis: { structure_correction: correction },
      });
      await onApply(result);
      onDraft(undefined);
    } catch (cause) {
      setError((cause as Error).message);
    } finally {
      setBusy(false);
    }
  };
  return (
    <details id="harmony-structure-editor" className="panel" style={{ padding: 20, marginBottom: 16 }}>
      <summary>拍点、小节与局部调性校正</summary>
      <Typography variant="body2" sx={{ my: 2 }}>
        时间均为原曲秒数。拍点可添加、删除或移动，保留零秒与歌曲末尾；首拍变化点必须落在拍点上。局部调性覆盖完整小节。
      </Typography>
      <fieldset disabled={disabled || busy} style={{ border: 0, padding: 0 }}>
        <Stack spacing={2}>
          <Typography variant="subtitle1">拍号变化</Typography>
          {meters.map((row, index) => (
            <Stack key={index} direction="row" sx={{ gap: 1, flexWrap: "wrap" }}>
              <TextField
                size="small"
                type="number"
                label={`第 ${index + 1} 段起点（秒）`}
                value={row[0]}
                onChange={(e) => updateCell("meters", index, 0, e.target.value)}
                slotProps={{ htmlInput: { min: 0, step: 0.01 } }}
              />
              <TextField
                select
                size="small"
                label={`第 ${index + 1} 段拍号`}
                value={row[1]}
                onChange={(e) => updateCell("meters", index, 1, e.target.value)}
                sx={{ minWidth: 120 }}
              >
                {Array.from({ length: 11 }, (_, i) => i + 2).map((n) => (
                  <MenuItem key={n} value={String(n)}>
                    {n}/4
                  </MenuItem>
                ))}
              </TextField>
              <Button onClick={() => updateRows("meters", meters.filter((_, i) => i !== index))}>移除第 {index + 1} 段</Button>
            </Stack>
          ))}
          <Button sx={{ alignSelf: "start" }} onClick={() => updateRows("meters", [...meters, ["0", "4"]])}>
            添加拍号变化
          </Button>
          <Typography variant="subtitle1">局部调性</Typography>
          {keys.map((row, index) => (
            <Stack key={index} direction="row" sx={{ gap: 1, flexWrap: "wrap" }}>
              {[0, 1].map((cell) => (
                <TextField
                  key={cell}
                  size="small"
                  type="number"
                  label={`调性 ${index + 1} ${cell ? "终点" : "起点"}（秒）`}
                  value={row[cell]}
                  onChange={(e) => updateCell("keys", index, cell, e.target.value)}
                  slotProps={{ htmlInput: { min: 0, step: 0.01 } }}
                />
              ))}
              <TextField
                select
                size="small"
                label={`调性 ${index + 1} 根音`}
                value={row[2]}
                onChange={(e) => updateCell("keys", index, 2, e.target.value)}
                sx={{ minWidth: 90 }}
              >
                {noteNames.map((name, root) => (
                  <MenuItem key={name} value={String(root)}>
                    {name}
                  </MenuItem>
                ))}
              </TextField>
              <TextField
                select
                size="small"
                label={`调性 ${index + 1} 调式`}
                value={row[3]}
                onChange={(e) => updateCell("keys", index, 3, e.target.value)}
                sx={{ minWidth: 100 }}
              >
                <MenuItem value="major">大调</MenuItem>
                <MenuItem value="minor">小调</MenuItem>
              </TextField>
              <Button onClick={() => updateRows("keys", keys.filter((_, i) => i !== index))}>移除调性 {index + 1}</Button>
            </Stack>
          ))}
          <Button
            sx={{ alignSelf: "start" }}
            onClick={() =>
              updateRows("keys", [
                ...keys,
                ["0", String(analysis.duration), String(analysis.key?.root || 0), analysis.key?.mode || "major"],
              ])
            }
          >
            添加局部调性
          </Button>
          <details>
            <summary>高级拍点输入</summary>
            <TextField
              fullWidth
              multiline
              minRows={3}
              maxRows={9}
              label="拍点秒数（空格或换行分隔）"
              value={value.beats}
              onChange={(e) => onDraft({ ...value, beats: e.target.value })}
            />
          </details>
          <Stack direction="row" sx={{ gap: 1, flexWrap: "wrap" }}>
            <Button onClick={() => void apply(false)}>校验并预览小节</Button>
            <Button variant="contained" onClick={() => void apply(true)}>
              确认并保存结构
            </Button>
            <Button disabled={!draft} onClick={() => onDraft(undefined)}>
              还原输入
            </Button>
          </Stack>
        </Stack>
      </fieldset>
      {analysis.structure_correction && (
        <Alert severity={analysis.structure_correction.confirmed ? "success" : "warning"} sx={{ mt: 2 }}>
          {analysis.structure_correction.bars.length} 个校正小节 ·{" "}
          {analysis.structure_correction.confirmed ? "已确认，保存后用于制作输出" : "派生结果待确认，制作输出暂不可使用"}
          。原始拍点、和弦与音高证据已保留；校正后的节奏型需要重新听审。
        </Alert>
      )}
      {error && (
        <Alert severity="error" sx={{ mt: 2 }}>
          {error}
        </Alert>
      )}
    </details>
  );
}
// #endregion

// #region Main Component
export default function HarmonyPanel({
  asset,
  project,
  initialTask,
  jobs,
  onJob,
  onDirty,
  onSaved,
  onActions,
  onSettings,
  preflight,
}: Props) {
  const assetId = asset.id;
  const initialContext = useRef(songView(assetId, "harmony"));
  type HarmonyEdit = Pick<SongHarmony, "key" | "segments" | "structure_correction">;
  const editable = (value: SongHarmony): HarmonyEdit => ({
    key: value.key,
    segments: value.segments,
    structure_correction: value.structure_correction ?? null,
  });

  const [structureDraft, setStructureDraft] = useState<StructureDraft>();
  const saving = useRef(false);
  const restoredTiming = useRef<{ start: string; end: string } | undefined>(undefined);
  const undo = useRef<SongHarmony[]>([]);
  const redo = useRef<SongHarmony[]>([]);
  const [onlyReview, setOnlyReview] = useState(initialTask === "harmony-review");
  const [result, setResult] = useState<Result>();
  const [analysis, setAnalysis] = useState<SongHarmony>();
  const modelIds = Object.keys(result?.models || {}).sort(
    (a, b) => (result?.models?.[a].order ?? 0) - (result?.models?.[b].order ?? 0),
  );
  const modelLabels = Object.fromEntries(
    Object.entries(result?.models || {}).map(([id, status]) => [id, status.label || id]),
  );

  const [scoreBpm, setScoreBpm] = useState("");
  const [scoreBeats, setScoreBeats] = useState(4);
  const [scoreOffset, setScoreOffset] = useState(0);
  const [displayTranspose, setDisplayTranspose] = useState(0);
  const [capo, setCapo] = useState(0);
  const [source, setSource] = useState("auto");
  const [model, setModel] = useState("spectral");
  const [meterSections, setMeterSections] = useState<MeterSection[]>([]);
  const [busy, setBusy] = useState(false);
  const [confirmAnalysis, setConfirmAnalysis] = useState(false);
  const [jobId, setJobId] = useState("");
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const [selected, setSelected] = useState(0);
  const [time, setTime] = useState(initialContext.current.time);
  const [rate, setRate] = useState(initialContext.current.rate || 1);
  const [playing, setPlaying] = useState(false);
  const [audioVersion, setAudioVersion] = useState(0);
  const [follow, setFollow] = useState(true);
  const [loop, setLoop] = useState(false);
  const [quiz, setQuiz] = useState(false);
  const [revealed, setRevealed] = useState(false);
  const [answerRoot, setAnswerRoot] = useState(0);
  const [answerQuality, setAnswerQuality] = useState("maj");
  const [answerMessage, setAnswerMessage] = useState("");
  const [showModelNames, setShowModelNames] = useState(false);
  const [zoom, setZoom] = useState(initialContext.current.zoom || 1);
  const [startDraft, setStartDraft] = useState("");
  const [endDraft, setEndDraft] = useState("");

  const audio = useRef<HTMLAudioElement>(null);
  const progressionScroll = useRef<HTMLDivElement>(null);
  const position = useRef(0);
  const restorePosition = useRef<number | null>(null);
  position.current = time;
  const synth = useRef<AudioContext | null>(null);
  const dirty = useRef(false);
  const generation = useRef(0);

  const job =
    jobs.find((value) => value.id === jobId) ||
    (!jobId
      ? jobs.find(
          (value) =>
            (value.source_asset_id || value.asset_id) === assetId &&
            value.operation === "harmony" &&
            ["queued", "running"].includes(value.status),
        )
      : undefined);
  useEffect(() => {
    if (job && !jobId) setJobId(job.id);
  }, [job?.id]);

  const pending = busy || (!!jobId && !job) || (!!job && ["queued", "running"].includes(job.status));
  const concealed = quiz && !revealed;
  const segment = analysis?.segments[selected];
  const contextTime = segment && time >= segment.start && time < segment.end ? time : segment?.start ?? 0;
  const structure = analysis ? effectiveStructure(analysis) : null;
  const inferredKey = useMemo(() => inferReferenceKey(analysis, structure?.bars), [analysis, structure?.bars]);
  const analysisWithKey = useMemo(
    () => (analysis && !analysis.key && inferredKey ? { ...analysis, key: inferredKey } : analysis),
    [analysis, inferredKey],
  );
  const selectedKey = analysisWithKey && segment ? localHarmonyKey(analysisWithKey, contextTime) : null;
  const selectedBar = structure?.bars.find((bar) => segment && bar.start <= contextTime && contextTime < bar.end);
  const invalidMeter = meterSections.some(
    (section, index) =>
      !Number.isFinite(section.start) ||
      section.start < 0 ||
      section.start >= (analysis?.duration ?? 7200) ||
      (index > 0 && section.start <= meterSections[index - 1].start),
  );
  const startValue = startDraft.trim() ? Number(startDraft) : NaN;
  const endValue = endDraft.trim() ? Number(endDraft) : NaN;
  const timingDraft = !!structureDraft || (!!segment && (startValue !== segment.start || endValue !== segment.end));
  const timingValid =
    !!analysis &&
    Number.isFinite(startValue) &&
    Number.isFinite(endValue) &&
    (analysis.segments[selected - 1]?.end || 0) <= startValue &&
    startValue < endValue &&
    endValue <= (analysis.segments[selected + 1]?.start ?? analysis.duration);
  const currentIndex = analysis ? activeSegmentIndex(analysis.segments, time) : -1;
  const visibleIndices = useMemo(
    () => analysis?.segments.flatMap((item, index) => (!onlyReview || !item.reviewed ? [index] : [])) || [],
    [analysis?.segments, onlyReview],
  );
  const progression = useVirtualizer<HTMLDivElement, HTMLButtonElement>({
    count: visibleIndices.length,
    getScrollElement: () => progressionScroll.current,
    estimateSize: () => 120,
    overscan: 4,
  });
  const scrollSegment = (index: number) => {
    const visible = visibleIndices.indexOf(index);
    if (visible >= 0) progression.scrollToIndex(visible, { align: "auto" });
  };
  const alignedCues = useMemo(() => alignedReferenceCues(project), [project]);
  const currentCue = activeCues(alignedCues, time)[0];
  const selectedCues = segment ? alignedCues.filter((cue) => cue.start < segment.end && cue.end > segment.start) : [];
  const comparisons = useMemo(
    () =>
      Object.entries(result?.analyses || {}).filter(
        ([id, value]) => id !== result?.current_model && value.same_source && !value.source_changed,
      ),
    [result],
  );
  const otherChordsAt = (at: number, currentLabel: string) =>
    comparisons
      .flatMap(([id, value]) => {
        const index = activeSegmentIndex(value.analysis.segments, at);
        return index < 0 ? [] : [{ id, label: chordLabel(value.analysis.segments[index]) }];
      })
      .sort((a, b) => sharedChordCharacters(currentLabel, b.label) - sharedChordCharacters(currentLabel, a.label));
  const differences = useMemo(
    () =>
      analysis
        ? harmonyDifferences(
            analysis.segments,
            comparisons.map(([id, value]) => [id, value.analysis.segments]),
            analysis.duration,
          )
        : [],
    [analysis, comparisons],
  );

  const markDirty = (value: boolean) => {
    dirty.current = value;
    onDirty(value);
  };

  const change = (value: SongHarmony) => {
    if (analysis) undo.current = [...undo.current.slice(-49), analysis];
    redo.current = [];
    setAnalysis(value);
    markDirty(true);
    setFollow(false);
    setLoop(false);
  };

  const restore = (forward = false) => {
    if (!analysis) return;
    const from = forward ? redo : undo;
    const to = forward ? undo : redo;
    const value = from.current.pop();
    if (!value) return;
    to.current = [...to.current.slice(-49), analysis];
    setAnalysis(value);
    setSelected(Math.min(selected, value.segments.length - 1));
    markDirty(true);
    setLoop(false);
    setFollow(false);
  };

  const updatePlayback = (media: HTMLAudioElement) => {
    if (restorePosition.current !== null) return;
    if (loop && segment && media.currentTime >= segment.end) media.currentTime = segment.start;
    if (media.dataset.stopAt && media.currentTime >= Number(media.dataset.stopAt)) {
      media.pause();
      delete media.dataset.stopAt;
    }
    setTime(media.currentTime);
  };

  const load = async () => {
    const request = ++generation.current;
    setBusy(true);
    setError("");
    try {
      const value = await api<Result>(`/assets/${assetId}/harmony`);
      if (request !== generation.current) return;
      restorePosition.current = position.current;
      setAudioVersion((version) => version + 1);
      const firstReview =
        initialTask === "harmony-review" ? (value.analysis?.segments.findIndex((item) => !item.reviewed) ?? -1) : -1;
      const selectedIndex =
        firstReview >= 0
          ? firstReview
          : Math.max(
              0,
              activeSegmentIndex(
                value.analysis?.segments || [],
                songView(assetId, "harmony").selectedTime ?? position.current,
              ),
            );
      setResult(value);
      setAnalysis(value.analysis || undefined);
      setStructureDraft(undefined);
      setSelected(selectedIndex);
      if (value.analysis && !songView(assetId, "harmony").zoom) {
        setZoom(Math.min(8, Math.max(1, Math.round(value.analysis.duration / 45))));
      }
      undo.current = [];
      redo.current = [];
      setMeterSections(value.analyses?.structured?.analysis.structure?.meter_sections || []);
      if (value.current_model) setModel(value.current_model);
      setStartDraft(String(value.analysis?.segments[selectedIndex]?.start ?? ""));
      setEndDraft(String(value.analysis?.segments[selectedIndex]?.end ?? ""));
      setJobId(value.job_id || "");
      setLoop(false);
      setRevealed(false);
      setAnswerMessage("");
      markDirty(false);
    } catch (cause) {
      if (request === generation.current) setError((cause as Error).message);
    } finally {
      if (request === generation.current) setBusy(false);
    }
  };

  useEffect(() => {
    restorePosition.current = songView(assetId, "harmony").time;
    position.current = songView(assetId, "harmony").time;
    setResult(undefined);
    setAnalysis(undefined);
    setTime(songView(assetId, "harmony").time);
    setJobId("");
    setMessage("");
    setPlaying(false);
    setLoop(false);
    setQuiz(false);
    setFollow(true);
    setSource("auto");
    void load();
    return () => {
      generation.current++;
    };
  }, [assetId]);

  useEffect(() => {
    if (!job || ["queued", "running"].includes(job.status)) return;
    setJobId("");
    if (["completed", "review"].includes(job.status)) {
      if (!dirty.current) {
        void load();
        onSaved?.();
      } else {
        setMessage("分析结果已就绪，请保存或保留草稿后重新载入。");
      }
    } else {
      setError(job.error || "分析已取消，已保存结果保持不变。");
    }
  }, [job?.id, job?.status]);

  useEffect(() => {
    const warn = (event: BeforeUnloadEvent) => {
      if (dirty.current) event.preventDefault();
    };
    window.addEventListener("beforeunload", warn);
    return () => {
      window.removeEventListener("beforeunload", warn);
      void synth.current?.close();
    };
  }, []);

  useEffect(() => {
    if (audio.current) {
      audio.current.playbackRate = rate;
      audio.current.preservesPitch = true;
    }
  }, [rate, assetId, result?.revision]);

  useEffect(() => {
    let frame = 0;
    const tick = () => {
      const media = audio.current;
      if (media) updatePlayback(media);
      frame = requestAnimationFrame(tick);
    };
    if (playing) frame = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(frame);
  }, [playing, loop, segment?.start, segment?.end]);

  useEffect(() => {
    if (follow && currentIndex >= 0 && !loop) {
      setSelected(currentIndex);
      scrollSegment(currentIndex);
    }
  }, [follow, currentIndex, loop]);

  useEffect(() => {
    progression.measure();
  }, [analysis?.segments, project.cues, showModelNames, quiz]);

  useEffect(() => {
    setRevealed(false);
    setAnswerMessage("");
  }, [selected, quiz]);

  useEffect(() => {
    setStartDraft(restoredTiming.current?.start ?? String(segment?.start ?? ""));
    setEndDraft(restoredTiming.current?.end ?? String(segment?.end ?? ""));
    restoredTiming.current = undefined;
  }, [selected, segment?.start, segment?.end]);

  const seek = (pos: number) => {
    if (audio.current) {
      audio.current.currentTime = pos;
      delete audio.current.dataset.stopAt;
    }
    setTime(pos);
    if (segment && (pos < segment.start || pos >= segment.end)) setLoop(false);
  };

  const snapshot = (value = analysis, allowStructure = false): SongHarmony => {
    if (!value) throw new Error("分析尚未载入。");
    if (structureDraft && !allowStructure) {
      const panel = document.getElementById("harmony-structure-editor") as HTMLDetailsElement | null;
      if (panel) {
        panel.open = true;
        panel.scrollIntoView({ block: "center" });
      }
      throw new Error("请先校验并确认结构输入，或还原输入。");
    }
    if (!segment || (startValue === segment.start && endValue === segment.end)) return value;
    if (!timingValid) throw new Error("起止时间必须位于相邻片段之间，且开始早于结束。");
    return {
      ...value,
      segments: value.segments.map((item, index) =>
        index === selected ? { ...item, start: startValue, end: endValue } : item,
      ),
    };
  };

  const selectSegment = (index: number, pos?: number) => {
    if (!analysis) return;
    try {
      if (timingDraft) change(snapshot());
    } catch (cause) {
      setError((cause as Error).message);
      return;
    }
    setSelected(index);
    setFollow(false);
    scrollSegment(index);
    setLoop(false);
    seek(pos ?? analysis.segments[index].start);
  };

  const confirmReview = () => {
    try {
      const value = snapshot();
      const reviewed = {
        ...value,
        segments: value.segments.map((item, index) => (index === selected ? { ...item, reviewed: true } : item)),
      };
      const next = nextReviewIndex(reviewed.segments, selected);
      change(reviewed);
      if (next >= 0) {
        setSelected(next);
        scrollSegment(next);
        seek(reviewed.segments[next].start);
      } else {
        setMessage("和声复核完成；模型分歧仍可单独比较。");
      }
    } catch (cause) {
      setError((cause as Error).message);
    }
  };

  const playSegment = async (repeat = false) => {
    if (!segment || !audio.current) return;
    let value;
    try {
      value = snapshot().segments[selected];
      if (timingDraft) change(snapshot());
    } catch (cause) {
      setError((cause as Error).message);
      return;
    }
    await synth.current?.suspend();
    setFollow(false);
    setLoop(repeat);
    audio.current.currentTime = value.start;
    if (!repeat) audio.current.dataset.stopAt = String(value.end);
    else delete audio.current.dataset.stopAt;
    try {
      await audio.current.play();
    } catch {
      setError("请再次点击播放，允许浏览器播放音频。");
    }
  };

  const audition = async (notes: number[], arpeggio = false) => {
    if (!notes.length) return;
    audio.current?.pause();
    setError("");
    try {
      await synth.current?.close();
      const context = new AudioContext();
      synth.current = context;
      await context.resume();
      notes.forEach((note, index) => {
        const start = context.currentTime + 0.05 + (arpeggio ? index * 0.45 : 0);
        const oscillator = context.createOscillator();
        const gain = context.createGain();
        oscillator.type = "triangle";
        oscillator.frequency.value = 440 * 2 ** ((note - 69) / 12);
        gain.gain.setValueAtTime(0, start);
        gain.gain.linearRampToValueAtTime(0.1 / notes.length, start + 0.02);
        gain.gain.exponentialRampToValueAtTime(0.001, start + 1.3);
        oscillator.connect(gain).connect(context.destination);
        oscillator.start(start);
        oscillator.stop(start + 1.4);
      });
    } catch (cause) {
      setError((cause as Error).message);
    }
  };

  useEffect(() => {
    if (!result || !analysis) return;
    rememberSong(assetId, { time, rate, model: result.current_model || model });
    rememberView(assetId, "harmony", { selectedTime: segment?.start, zoom });
  }, [time, selected, zoom, rate, result?.current_model]);

  useEffect(
    () => () => {
      rememberSong(assetId, { time: position.current }, true);
    },
    [assetId],
  );

  const save = async (supplied?: SongHarmony): Promise<Result> => {
    if (!analysis || !result || result.source_changed || pending || saving.current) {
      throw new Error("请等待处理完成。");
    }
    const value = snapshot(supplied || analysis, !!supplied);
    if (!dirty.current && !timingDraft && !supplied) return result;
    if (timingDraft || supplied) change(value);
    saving.current = true;
    setBusy(true);
    const request = generation.current;
    try {
      const saved = await api<Result>(`/assets/${assetId}/harmony`, {
        method: "PUT",
        body: JSON.stringify({ revision: result.revision, analysis: editable(value) }),
      });
      if (request !== generation.current) throw new Error("歌曲已切换，请重新执行。");
      restorePosition.current = position.current;
      setResult(saved);
      setAnalysis(saved.analysis || undefined);
      markDirty(false);
      setMessage("和声校正已保存。");
      setStructureDraft(undefined);
      onSaved?.();
      return saved;
    } finally {
      saving.current = false;
      if (request === generation.current) setBusy(false);
    }
  };

  useEffect(() => {
    onActions?.({
      isSaving: () => saving.current,
      save,
      discard: () => {
        undo.current = [];
        redo.current = [];
        markDirty(false);
      },
    });
  });

  const exportSnapshot = async (fn: (value: SongHarmony, revision: string) => unknown) => {
    setError("");
    try {
      const saved = await save();
      if (!saved.analysis) throw new Error("分析尚未载入。");
      await fn(saved.analysis, saved.revision);
    } catch (cause) {
      setError((cause as Error).message);
    }
  };

  const moveDifference = (forward: boolean) => {
    const target = forward
      ? differences.find((d) => d.start > time + 0.01) || differences[0]
      : [...differences].reverse().find((d) => d.start < time - 0.01) || differences.at(-1);
    if (!target || !analysis) return;
    selectSegment(Math.max(0, activeSegmentIndex(analysis.segments, target.start)), target.start);
  };

  const edit = (value: Partial<Segment>) => {
    if (!analysis || !segment || pending) return;
    setFollow(false);
    setLoop(false);
    const changedChord = value.root !== undefined || value.quality !== undefined || value.bass !== undefined;
    try {
      const current = snapshot();
      const selectedSegment = current.segments[selected];
      const updated = changedChord
        ? editChord(
            selectedSegment,
            value.root === undefined ? segment.root : value.root,
            value.quality || segment.quality,
            value.bass === undefined ? segment.bass : value.bass,
          )
        : { ...selectedSegment, ...value, reviewed: true };
      change({
        ...current,
        segments: current.segments.map((item, index) => (index === selected ? updated : item)),
      });
    } catch (cause) {
      setError((cause as Error).message);
    }
  };

  const download = (blob: Blob, suffix: string, kind = "harmony") => {
    saveBlob(blob, `${asset.title || "song"}-${kind}.${suffix}`);
  };

  const audioUrl = `/api/assets/${encodeURIComponent(assetId)}/harmony/audio?${new URLSearchParams({
    token: readToken(),
    revision: result?.revision || "",
  })}`;
  const visibleCue = currentCue || alignedCues.find((cue) => cue.start > time && cue.start - time < 3);

  const analyzeSong = async () => {
    if (model === "structured" && invalidMeter) {
      setError("拍号变化点须按时间递增且位于歌曲内。");
      return;
    }
    setConfirmAnalysis(false);
    setBusy(true);
    setError("");
    setMessage("");
    const request = generation.current;
    try {
      if (
        preflight &&
        !(await preflight([{ id: "harmony", model_id: model }], {
          label: "分析歌曲和声",
          assetId,
          revision: result?.revision,
          revisionPath: "harmony",
        }))
      ) {
        return;
      }
      const value = await post<Job>(`/assets/${assetId}/harmony/analyze`, {
        source,
        model,
        ...(model === "structured" ? { meter_sections: meterSections } : {}),
      });
      onJob(value);
      if (request === generation.current) {
        setJobId(value.id);
        markDirty(false);
      }
    } catch (cause) {
      if (request === generation.current) setError((cause as Error).message);
    } finally {
      if (request === generation.current) setBusy(false);
    }
  };

  return (
    <section className="page-enter harmony-page song-harmony">
      <div className="panel harmony-toolbar">
        <TextField
          select
          label="分析音轨"
          value={source}
          disabled={pending}
          onChange={(event) => setSource(event.target.value)}
          sx={{ minWidth: 190 }}
        >
          <MenuItem value="auto">自动 · 优先伴奏</MenuItem>
          <MenuItem value="source">原始歌曲</MenuItem>
          <MenuItem value="instrumental" disabled={asset.kind !== "project"}>
            工程伴奏
          </MenuItem>
        </TextField>
        <TextField
          select
          label="和弦模型"
          value={modelIds.includes(model) ? model : ""}
          disabled={pending || !modelIds.length}
          onChange={(event) => setModel(event.target.value)}
          sx={{ minWidth: 190 }}
        >
          {!modelIds.length && <MenuItem value="">正在读取模型描述…</MenuItem>}
          {modelIds.map((id) => (
            <MenuItem value={id} key={id}>
              {modelLabels[id]}
              {result?.models?.[id]?.ready === false ? " · 未准备" : ""}
            </MenuItem>
          ))}
        </TextField>
        {!!result?.current_model && (
          <TextField
            select
            label="已保存的模型分析"
            value={result.current_model}
            disabled={pending}
            onChange={async (event) => {
              if (dirty.current && !window.confirm("切换模型会放弃未保存的和弦校正，继续吗？")) return;
              setBusy(true);
              setError("");
              const request = generation.current;
              try {
                const value = await api<Result>(`/assets/${assetId}/harmony/select`, {
                  method: "PUT",
                  body: JSON.stringify({ revision: result.revision, model: event.target.value }),
                });
                if (request !== generation.current) return;
                restorePosition.current = position.current;
                setResult(value);
                setAnalysis(value.analysis || undefined);
                setSelected(0);
                progressionScroll.current?.scrollTo({ top: 0 });
                undo.current = [];
                redo.current = [];
                setModel(value.current_model || "spectral");
                markDirty(false);
                onSaved?.();
              } catch (cause) {
                if (request === generation.current) setError((cause as Error).message);
              } finally {
                if (request === generation.current) setBusy(false);
              }
            }}
            sx={{ minWidth: 190 }}
          >
            {modelIds
              .filter((id) => result.analyses?.[id])
              .map((id) => (
                <MenuItem key={id} value={id}>
                  {modelLabels[id]}
                  {result.analyses[id].source_changed ? " · 音源已变" : ""}
                </MenuItem>
              ))}
          </TextField>
        )}
        <Button
          variant="contained"
          disabled={pending || !result}
          onClick={() => {
            if (analysis) setConfirmAnalysis(true);
            else void analyzeSong();
          }}
        >
          {analysis ? "重新分析歌曲" : "分析歌曲"}
        </Button>
      </div>

      {model === "structured" && (
        <Stack className="panel" sx={{ p: 2, mb: 2, gap: 1.5 }}>
          <Typography variant="subtitle1">分段拍号（可选）</Typography>
          <Typography variant="body2" color="text.secondary">
            填写每段首拍的时间与拍号，起点对齐最近拍点，持续到下一段。当前支持四分音符为一拍；重新分析后生效。未设置的部分显示重拍候选区间。
          </Typography>
          {meterSections.map((section, index) => (
            <Stack key={index} direction="row" sx={{ gap: 1, flexWrap: "wrap", alignItems: "center" }}>
              <TextField
                label={`第 ${index + 1} 段首拍（秒）`}
                type="number"
                size="small"
                value={section.start}
                disabled={pending}
                onChange={(event) =>
                  setMeterSections(
                    meterSections.map((item, i) => (i === index ? { ...item, start: Number(event.target.value) } : item)),
                  )
                }
              />
              <TextField
                select
                label={`第 ${index + 1} 段拍号`}
                size="small"
                value={section.numerator}
                disabled={pending}
                sx={{ minWidth: 120 }}
                onChange={(event) =>
                  setMeterSections(
                    meterSections.map((item, i) =>
                      i === index ? { ...item, numerator: Number(event.target.value) } : item,
                    ),
                  )
                }
              >
                {Array.from({ length: 11 }, (_, i) => i + 2).map((beats) => (
                  <MenuItem key={beats} value={beats}>
                    {beats}/4
                  </MenuItem>
                ))}
              </TextField>
              <Button disabled={pending} onClick={() => setMeterSections(meterSections.filter((_, i) => i !== index))}>
                移除第 {index + 1} 段
              </Button>
            </Stack>
          ))}
          <Button
            sx={{ alignSelf: "flex-start" }}
            disabled={pending || meterSections.length >= 64}
            onClick={() =>
              setMeterSections([
                ...meterSections,
                {
                  start: Number(Math.max(time, (meterSections.at(-1)?.start ?? -1) + 1).toFixed(3)),
                  numerator: 4,
                  denominator: 4,
                },
              ])
            }
          >
            添加拍号段
          </Button>
          {invalidMeter && <Alert severity="warning">拍号变化点须按时间递增且位于歌曲内。</Alert>}
        </Stack>
      )}

      <Dialog open={confirmAnalysis} onClose={() => setConfirmAnalysis(false)} aria-labelledby="harmony-analysis-confirm-title">
        <DialogTitle id="harmony-analysis-confirm-title">重新分析歌曲</DialogTitle>
        <DialogContent>
          <DialogContentText>将更新 {modelLabels[model]} 的分析结果及手工校正。确认开始分析吗？</DialogContentText>
        </DialogContent>
        <DialogActions>
          <Button onClick={() => setConfirmAnalysis(false)}>取消</Button>
          <Button variant="contained" disabled={pending} onClick={() => void analyzeSong()}>
            开始分析
          </Button>
        </DialogActions>
      </Dialog>

      {result?.models?.[model]?.ready === false && (
        <Alert severity="info" sx={{ my: 1 }}>
          所选模型需要先准备官方源码、权重和运行依赖。
          {onSettings && <Button onClick={() => onSettings(model)}>准备所选模型</Button>}
          路径与步骤见{" "}
          <a href="https://github.com/DogTwoMey/tiny-ktv/blob/main/docs/SONG_HARMONY.md" target="_blank" rel="noreferrer">
            歌曲和声文档
          </a>
          。
        </Alert>
      )}
      {dirty.current && <Chip size="small" color="warning" label="有未保存的和弦校正" sx={{ mb: 1 }} />}
      {error && (
        <Alert severity="error" sx={{ my: 2 }} onClose={() => setError("")}>
          {error}
          <Button
            disabled={pending}
            onClick={() => {
              if (!dirty.current || window.confirm("重新载入会放弃未保存的修改，继续吗？")) void load();
            }}
          >
            重新载入
          </Button>
        </Alert>
      )}
      {message && (
        <Alert severity="success" sx={{ my: 2 }}>
          {message}
        </Alert>
      )}
      {pending && (
        <Stack direction="row" sx={{ gap: 2, alignItems: "center", my: 2 }}>
          <CircularProgress size={20} />
          <Typography>{job?.stage || "正在读取歌曲…"}</Typography>
          {jobId && (
            <Button
              onClick={async () => {
                try {
                  onJob(await post<Job>(`/jobs/${jobId}/cancel`));
                } catch (cause) {
                  setError((cause as Error).message);
                }
              }}
            >
              取消分析
            </Button>
          )}
        </Stack>
      )}
      {result?.source_changed && (
        <Alert severity="warning" sx={{ my: 2 }}>
          歌曲音轨已变化，请重新分析后再按时间轴练习。
        </Alert>
      )}

      {analysis && (
        <>
          <div className="panel harmony-song-player">
            <Stack direction="row" sx={{ gap: 1, flexWrap: "wrap", alignItems: "center", mb: 2 }}>
              <Chip label={`${analysis.segments.length} 个和声片段`} />
              <Chip label={`分析音轨：${analysis.source?.label || "歌曲音轨"}`} />
              <TextField
                select
                size="small"
                label="参考调性"
                value={!concealed && analysis.key ? `${analysis.key.root}:${analysis.key.mode}` : "unknown"}
                disabled={pending || concealed}
                onChange={(event) => {
                  const [root, mode] = event.target.value.split(":");
                  change({
                    ...analysis,
                    key:
                      root === "unknown"
                        ? null
                        : { root: Number(root), mode: mode as "major" | "minor", confidence: 1, reviewed: true },
                  });
                }}
                sx={{ minWidth: 195 }}
              >
                <MenuItem value="unknown">
                  {!concealed && inferredKey
                    ? `自动参考：${noteNames[inferredKey.root]} ${inferredKey.mode === "major" ? "大调" : "小调"}`
                    : "未确定"}
                </MenuItem>
                {noteNames.flatMap((name, root) => [
                  <MenuItem key={`${root}:major`} value={`${root}:major`}>
                    {name} 大调
                  </MenuItem>,
                  <MenuItem key={`${root}:minor`} value={`${root}:minor`}>
                    {name} 小调
                  </MenuItem>,
                ])}
              </TextField>
              <Typography variant="caption" color="text.secondary">
                调性与和弦是待听审的估计；匹配度不是正确率。
              </Typography>
            </Stack>
            {analysis.warnings.map((warning, index) => (
              <Typography key={index} variant="body2" color="text.secondary">
                {warning}
              </Typography>
            ))}
            {analysis.structure && (
              <Typography variant="body2">
                {structure!.bars.length} 个小节区间 · 旋律有效覆盖 {Math.round(analysis.structure.melody_coverage * 100)}% ·{" "}
                {analysis.structure_correction ? "使用人工校正小节" : "调性与节奏随小节估计"}
              </Typography>
            )}
            <audio
              key={`${assetId}:${audioVersion}`}
              ref={audio}
              aria-label="歌曲和声试听"
              controls
              src={audioUrl}
              preload="metadata"
              onPlay={() => setPlaying(true)}
              onPause={() => setPlaying(false)}
              onLoadedMetadata={(event) => {
                event.currentTarget.playbackRate = rate;
                event.currentTarget.preservesPitch = true;
                const restored = Math.min(restorePosition.current ?? position.current, event.currentTarget.duration);
                restorePosition.current = null;
                event.currentTarget.currentTime = restored;
                setTime(restored);
              }}
              onTimeUpdate={(event) => updatePlayback(event.currentTarget)}
              onSeeked={(event) => updatePlayback(event.currentTarget)}
              onEnded={() => {
                if (loop && segment && audio.current) {
                  audio.current.currentTime = segment.start;
                  void audio.current.play().catch(() => setError("请点击播放继续循环。"));
                } else {
                  setPlaying(false);
                }
              }}
              onError={() => setError("歌曲试听音轨无法读取，请检查素材并重新载入。")}
            />
            <Waveform assetId={assetId} time={time} onSeek={seek} source="harmony" revision={result?.revision} />
            {visibleCue && (
              <div className="harmony-lyric-pair" aria-label="和弦与歌词同步视图">
                <div className="harmony-lyric-chords">
                  {analysis.segments.map((item, index) =>
                    item.start < visibleCue.end && item.end > visibleCue.start && chordLabel(item) !== "/" ? (
                      <button
                        key={index}
                        style={{
                          left: `${Math.max(
                            0,
                            Math.min(95, ((item.start - visibleCue.start) / (visibleCue.end - visibleCue.start)) * 100),
                          )}%`,
                        }}
                        onClick={() => selectSegment(index)}
                        aria-label={`跳转到 ${chordLabel(item)} 和弦`}
                      >
                        {concealed ? "?" : chordLabel(item)}
                      </button>
                    ) : null,
                  )}
                </div>
                {visibleCue.singer_id && <div className="harmony-lyric-singer">{singerLabel(visibleCue, project)}</div>}
                <div className="harmony-lyric-text">
                  <LyricLine cue={visibleCue} time={time} />
                </div>
              </div>
            )}
            {!project.cues.length && (
              <Typography variant="body2" color="text.secondary">
                为工程添加歌词后，这里会显示和弦与歌词的同步视图。
              </Typography>
            )}
            <Stack direction="row" sx={{ gap: 2, flexWrap: "wrap", alignItems: "center", mt: 1 }}>
              <Typography>
                {formatTime(time)} / {formatTime(analysis.duration)}
              </Typography>
              <TextField
                select
                size="small"
                label="练习速度"
                value={rate}
                onChange={(event) => setRate(Number(event.target.value))}
                sx={{ minWidth: 110 }}
              >
                {[0.5, 0.75, 1, 1.25].map((value) => (
                  <MenuItem key={value} value={value}>
                    {value}×
                  </MenuItem>
                ))}
              </TextField>
              <FormControlLabel
                label="跟随播放"
                control={
                  <Checkbox
                    disabled={timingDraft}
                    checked={follow}
                    onChange={(_, value) => {
                      setFollow(value);
                      if (value) setLoop(false);
                    }}
                  />
                }
              />
              <FormControlLabel
                label="隐藏答案听辨"
                control={<Checkbox disabled={timingDraft} checked={quiz} onChange={(_, value) => setQuiz(value)} />}
              />
            </Stack>
          </div>

          <div className="panel harmony-timeline-panel">
            <div className="harmony-timeline-heading">
              <Typography variant="h6">和弦时间轴</Typography>
              <Stack direction="row" sx={{ gap: 2, alignItems: "center" }}>
                <Typography variant="caption">缩放</Typography>
                <Slider
                  aria-label="和弦时间轴缩放"
                  min={1}
                  max={8}
                  step={1}
                  value={zoom}
                  onChange={(_, value) => setZoom(Number(value))}
                  sx={{ width: 100 }}
                />
              </Stack>
            </div>
            {currentCue && (
              <div className="harmony-timeline-current-lyric" aria-label="当前对齐歌词">
                <LyricLine cue={currentCue} time={time} />
              </div>
            )}
            <div className="harmony-timeline-scroll">
              <div style={{ width: `${zoom * 100}%` }}>
                <Chroma analysis={analysis} time={time} onSeek={seek} concealed={quiz} />
                <div className="harmony-current-model">{modelLabels[result?.current_model || ""] || "当前和声分析"} · 当前轨道</div>
                <div className="chord-timeline">
                  {analysis.segments.map((item, index) => (
                    <button
                      key={index}
                      className={`${index === selected ? "selected" : ""} ${index === currentIndex ? "playing" : ""} ${
                        (analysis.method.startsWith("spectral-")
                          ? item.confidence < SONG_HARMONY_MIN_CONFIDENCE
                          : analysis.method !== "crema") && !item.reviewed
                          ? "uncertain"
                          : ""
                      }`}
                      style={{
                        left: `${(item.start / analysis.duration) * 100}%`,
                        width: `${((item.end - item.start) / analysis.duration) * 100}%`,
                      }}
                      aria-label={`${formatTime(item.start)} ${quiz ? "和弦片段" : chordLabel(item)}`}
                      aria-pressed={index === selected}
                      onClick={() => selectSegment(index)}
                      title={`${item.start.toFixed(2)}–${item.end.toFixed(2)} 秒${quiz ? "" : ` · ${chordLabel(item)}`}`}
                    >
                      {quiz ? "?" : chordLabel(item)}
                    </button>
                  ))}
                </div>
                {!concealed &&
                  comparisons.map(([id, value]) => (
                    <div className="harmony-comparison-lane" key={id}>
                      <span>{modelLabels[id]}</span>
                      <div className="chord-timeline">
                        {value.analysis.segments.map((item, index) => (
                          <span
                            key={index}
                            className={item.start <= time && time < item.end ? "playing" : ""}
                            style={{
                              left: `${(item.start / analysis.duration) * 100}%`,
                              width: `${((item.end - item.start) / analysis.duration) * 100}%`,
                            }}
                            title={`${modelLabels[id]} · ${formatTime(item.start)} · ${chordLabel(item)}`}
                          >
                            {chordLabel(item)}
                          </span>
                        ))}
                      </div>
                    </div>
                  ))}
                {!concealed && analysis.structure && (
                  <div className="harmony-comparison-lane">
                    <span>小节 / 重拍候选区间 · 局部调性 · 节奏</span>
                    <div className="chord-timeline">
                      {structure!.bars.map((bar, index) => (
                        <button
                          key={index}
                          onClick={() => seek(bar.start)}
                          style={{
                            left: `${(bar.start / analysis.duration) * 100}%`,
                            width: `${((bar.end - bar.start) / analysis.duration) * 100}%`,
                          }}
                          title={`第 ${index + 1} 区间 · ${barMeterLabel(bar)} · ${Math.round(bar.bpm)} BPM${
                            bar.key ? ` · ${noteNames[bar.key.root]}${bar.key.mode === "major" ? "大调" : "小调"}（估计）` : ""
                          }`}
                        >
                          {index + 1} · {barMeterLabel(bar)}
                        </button>
                      ))}
                    </div>
                  </div>
                )}
                {!!alignedCues.length && (
                  <div className="harmony-lyrics-timeline" aria-label="对齐歌词时间轴">
                    {alignedCues.map((cue, index) => (
                      <button
                        key={index}
                        className={cue === currentCue ? "active" : ""}
                        style={{
                          left: `${(cue.start / analysis.duration) * 100}%`,
                          width: `${((cue.end - cue.start) / analysis.duration) * 100}%`,
                        }}
                        onClick={() => seek(cue.start)}
                        title={cueText(cue)}
                      >
                        {cueText(cue)}
                      </button>
                    ))}
                  </div>
                )}
                <div className="timeline-scale">
                  <span>0:00</span>
                  <span>{formatTime(analysis.duration / 2)}</span>
                  <span>{formatTime(analysis.duration)}</span>
                </div>
              </div>
            </div>
            <Typography variant="caption" color="text.secondary">
              上图显示十二音级的能量。点击和弦定位；斜纹表示匹配偏弱、需要听审的片段。罗马数字按参考调性标注音级。
            </Typography>
          </div>

          {!concealed && (
            <div className="panel" style={{ padding: 16, marginBottom: 16 }}>
              <Stack direction="row" sx={{ gap: 1, flexWrap: "wrap", alignItems: "center" }}>
                <Button disabled={!differences.length || pending} onClick={() => moveDifference(false)}>
                  上一处分歧
                </Button>
                <Button disabled={!differences.length || pending} onClick={() => moveDifference(true)}>
                  下一处分歧
                </Button>
                <Typography>{differences.length} 处标签 / 边界差异</Typography>
                <FormControlLabel
                  label="仅看待复核"
                  control={<Checkbox checked={onlyReview} onChange={(_, checked) => setOnlyReview(checked)} />}
                />
              </Stack>
              <details>
                <summary>分歧区间与模型候选</summary>
                {differences.slice(0, 200).map((item, index) => (
                  <Stack key={index} direction="row" sx={{ gap: 1, flexWrap: "wrap", my: 1 }}>
                    <Button
                      onClick={() => {
                        selectSegment(Math.max(0, activeSegmentIndex(analysis.segments, item.start)), item.start);
                      }}
                    >
                      {formatTime(item.start)}–{formatTime(item.end)} · {item.kind === "label" ? "标签不同" : "边界不同"} ·{" "}
                      {modelLabels[item.model]}：{item.label}
                    </Button>
                    <Button
                      disabled={pending || timingDraft}
                      onClick={() => {
                        const value = result?.analyses[item.model]?.analysis.segments;
                        const candidate = value?.[activeSegmentIndex(value, (item.start + item.end) / 2)];
                        if (candidate) {
                          change({ ...analysis, segments: adoptChord(analysis.segments, candidate, item.start, item.end) });
                        }
                      }}
                    >
                      采纳此区间
                    </Button>
                  </Stack>
                ))}
              </details>
              {analysis.structure && (
                <details>
                  <summary>原始与解码证据</summary>
                  {(["raw_chords", "decoded_chords"] as const).map((field) => (
                    <div key={field}>
                      <Typography>
                        {field === "raw_chords" ? "模型原始片段" : "结构解码片段"} ·{" "}
                        {analysis.structure![field]?.length || 0} 段
                      </Typography>
                      <div className="chord-timeline">
                        {(analysis.structure![field] || [])
                          .filter((_, i, values) => i % Math.max(1, Math.ceil(values.length / (800 * zoom))) === 0)
                          .map((item, index) => (
                            <button
                              key={index}
                              style={{
                                left: `${(item.start / analysis.duration) * 100}%`,
                                width: `${((item.end - item.start) / analysis.duration) * 100}%`,
                              }}
                              title={`${item.start.toFixed(3)}–${item.end.toFixed(3)} · ${chordLabel(item)}`}
                              onClick={() => seek(item.start)}
                            >
                              {chordLabel(item)}
                            </button>
                          ))}
                      </div>
                    </div>
                  ))}
                  <Typography>
                    可靠音高帧 · {analysis.structure.pitch_trace?.filter((frame) => frame.reliable).length || 0} 帧
                  </Typography>
                  <svg viewBox="0 0 800 120" style={{ width: "100%", height: 120 }} aria-label="可靠音高证据轨">
                    {(analysis.structure.pitch_trace || [])
                      .filter(
                        (frame, index, frames) =>
                          frame.reliable &&
                          frame.hz &&
                          index % Math.max(1, Math.ceil(frames.length / (800 * zoom))) === 0,
                      )
                      .map((frame, index) => (
                        <circle
                          key={index}
                          cx={(frame.time / analysis.duration) * 800}
                          cy={Math.max(3, Math.min(117, 117 - (69 + 12 * Math.log2(frame.hz! / 440) - 36) * 2))}
                          r="1.5"
                          fill="currentColor"
                        >
                          <title>
                            {frame.time.toFixed(3)} 秒 · {frame.hz?.toFixed(1)} Hz
                          </title>
                        </circle>
                      ))}
                  </svg>
                  {!analysis.structure.evidence && <Typography>此结果未保存模型证据。</Typography>}
                  {analysis.structure.evidence?.scores.map((score) => (
                    <Typography key={score.target} variant="body2">
                      {score.target} · {score.score_type} · 未校准
                    </Typography>
                  ))}
                </details>
              )}
            </div>
          )}

          <div className="harmony-workbench">
            <div className="panel harmony-inspector">
              {segment ? (
                <>
                  <Typography variant="overline">
                    片段 {selected + 1} · {segment.start.toFixed(2)}–{segment.end.toFixed(2)} 秒
                  </Typography>
                  <Typography variant="h4">
                    {concealed
                      ? "听一听，这是什么和弦？"
                      : `${chordLabel(segment)}${selectedKey ? ` · ${chordRoman(segment, selectedKey)}` : ""}`}
                  </Typography>
                  {!concealed && selectedBar && (
                    <Typography variant="body2" sx={{ my: 1 }}>
                      {barMeterLabel(selectedBar)} · {Math.round(selectedBar.bpm)} BPM · 局部调性
                      {selectedKey?.reviewed ? "（已修订）" : "（估计）"}：
                      {selectedKey
                        ? `${noteNames[selectedKey.root]}${selectedKey.mode === "major" ? "大调" : "小调"}${
                            selectedKey.confidence < 0.3 ? "（待核对）" : ""
                          }`
                        : "未确定"}{" "}
                      · 半拍起音强弱：
                      {selectedBar.pattern.map((value) => (value > 0.65 ? "●" : value > 0.25 ? "◐" : "·")).join(" ") ||
                        "待听审"}
                    </Typography>
                  )}
                  {!concealed && !!comparisons.length && (
                    <div className="harmony-other-chords">
                      {otherChordsAt(
                        segment.start <= time && time < segment.end ? time : (segment.start + segment.end) / 2,
                        chordLabel(segment),
                      ).map(({ id, label }) => (
                        <span key={id}>
                          {modelLabels[id]}：<strong>{label}</strong>
                        </span>
                      ))}
                    </div>
                  )}
                  {!!segment && !!selectedCues.length && (
                    <div
                      className={`harmony-segment-lyric ${currentCue && selectedCues.includes(currentCue) ? "active" : ""}`}
                    >
                      <span>对齐歌词</span>
                      <CoveredLyrics
                        cues={selectedCues}
                        start={segment.start}
                        end={segment.end}
                        project={project}
                        activeCue={currentCue}
                      />
                    </div>
                  )}
                  {!concealed && (
                    <Typography color="text.secondary">
                      {segment.reviewed
                        ? "手工校正"
                        : analysis.method === "crema"
                          ? `模型置信值 ${Math.round(segment.confidence * 100)}%`
                          : analysis.method.startsWith("spectral-")
                            ? `模板匹配度 ${Math.round(segment.confidence * 100)}%`
                            : "模型估计 · 待核对"}{" "}
                      · {chordNotes(segment).map((note) => noteNames[note % 12]).join(" · ") || "请结合原曲判断此段和声"}
                    </Typography>
                  )}
                  {!concealed && (
                    <ChordLearning
                      chord={segment}
                      transpose={displayTranspose}
                      capo={capo}
                      onTranspose={setDisplayTranspose}
                      onCapo={setCapo}
                    />
                  )}
                  <Stack direction="row" sx={{ gap: 1, flexWrap: "wrap", my: 2 }}>
                    <Button variant="contained" disabled={result?.source_changed || pending} onClick={() => void playSegment()}>
                      听原曲此段
                    </Button>
                    <Button
                      variant={loop ? "contained" : "outlined"}
                      disabled={result?.source_changed || pending}
                      onClick={() => {
                        if (loop) setLoop(false);
                        else void playSegment(true);
                      }}
                    >
                      {loop ? "结束循环" : "循环此段"}
                    </Button>
                    <Button
                      onClick={() => {
                        audio.current?.pause();
                        void synth.current?.suspend();
                      }}
                    >
                      停止试听
                    </Button>
                  </Stack>
                  {concealed ? (
                    <Stack spacing={2}>
                      <Typography variant="body2">
                        先听原曲，再选择根音和性质。揭示的是当前分析结果，可以在听审后修正。
                      </Typography>
                      <Stack direction="row" spacing={1}>
                        <TextField
                          select
                          fullWidth
                          label="听辨根音"
                          value={answerRoot}
                          onChange={(event) => setAnswerRoot(Number(event.target.value))}
                        >
                          {noteNames.map((name, index) => (
                            <MenuItem value={index} key={name}>
                              {name}
                            </MenuItem>
                          ))}
                        </TextField>
                        <TextField
                          select
                          fullWidth
                          label="听辨性质"
                          value={answerQuality}
                          onChange={(event) => setAnswerQuality(event.target.value)}
                        >
                          {qualities.map(([value, label]) => (
                            <MenuItem value={value} key={value}>
                              {label}
                            </MenuItem>
                          ))}
                        </TextField>
                      </Stack>
                      <Button
                        variant="outlined"
                        onClick={() => {
                          setRevealed(true);
                          setAnswerMessage(
                            segment.quality === answerQuality && (answerQuality === "N" || segment.root === answerRoot)
                              ? "与当前分析一致。可以继续听原曲核对。"
                              : `当前参考为 ${chordLabel(segment)}。请对照原曲与和弦示范，必要时修正分析。`,
                          );
                        }}
                      >
                        核对参考答案
                      </Button>
                    </Stack>
                  ) : (
                    <>
                      {answerMessage && (
                        <Alert severity="info" sx={{ my: 2 }}>
                          {answerMessage}
                        </Alert>
                      )}
                      <Stack direction="row" sx={{ gap: 1, flexWrap: "wrap", mb: 2 }}>
                        <Button disabled={!chordNotes(segment).length} onClick={() => void audition(chordNotes(segment))}>
                          和弦示范
                        </Button>
                        <Button
                          disabled={!chordNotes(segment).length}
                          onClick={() => void audition(chordNotes(segment), true)}
                        >
                          分解示范
                        </Button>
                        {quiz && (
                          <Button
                            disabled={timingDraft}
                            onClick={() => {
                              setRevealed(false);
                              setAnswerMessage("");
                            }}
                          >
                            再次听辨
                          </Button>
                        )}
                      </Stack>
                      <div className="chord-note-buttons">
                        {noteNames.map((name, index) => (
                          <button
                            key={name}
                            className={chordNotes(segment).some((note) => note % 12 === index) ? "active" : ""}
                            onClick={() => void audition([48 + index])}
                            aria-label={`试听音级 ${name}`}
                          >
                            {name}
                          </button>
                        ))}
                      </div>
                      <fieldset disabled={pending} className="harmony-correction">
                        <legend>校正当前片段</legend>
                        <TextField
                          select
                          label="和弦根音"
                          value={segment.root ?? 0}
                          disabled={pending || ["N", "other"].includes(segment.quality)}
                          onChange={(event) => edit({ root: Number(event.target.value) })}
                        >
                          {noteNames.map((name, index) => (
                            <MenuItem value={index} key={name}>
                              {name}
                            </MenuItem>
                          ))}
                        </TextField>
                        <TextField
                          select
                          label="和弦性质"
                          value={segment.quality}
                          disabled={pending}
                          onChange={(event) =>
                            edit({
                              quality: event.target.value as Segment["quality"],
                              root: event.target.value === "N" ? null : (segment.root ?? 0),
                            })
                          }
                        >
                          {qualities.map(([value, label]) => (
                            <MenuItem value={value} key={value} disabled={value === "other"}>
                              {label}
                            </MenuItem>
                          ))}
                        </TextField>
                        <TextField
                          select
                          label="斜杠低音"
                          value={segment.bass ?? "none"}
                          disabled={pending || segment.quality === "N"}
                          onChange={(event) =>
                            edit({ bass: event.target.value === "none" ? null : Number(event.target.value) })
                          }
                        >
                          <MenuItem value="none">根音位置</MenuItem>
                          {noteNames.map((name, index) => (
                            <MenuItem key={name} value={index}>
                              {name}
                            </MenuItem>
                          ))}
                        </TextField>
                        <TextField
                          select
                          label="扩展和弦"
                          value="choose"
                          disabled={pending}
                          onChange={(event) => {
                            change({
                              ...analysis,
                              segments: analysis.segments.map((item, index) =>
                                index === selected ? editChord(item, item.root ?? 0, event.target.value) : item,
                              ),
                            });
                          }}
                        >
                          <MenuItem value="choose">选择已定义音符的扩展</MenuItem>
                          {Object.entries(extensions).map(([id, value]) => (
                            <MenuItem key={id} value={id}>
                              {value.suffix}
                            </MenuItem>
                          ))}
                        </TextField>
                        <TextField
                          type="number"
                          label="开始（秒）"
                          value={startDraft}
                          error={timingDraft && !timingValid}
                          onChange={(event) => {
                            setStartDraft(event.target.value);
                            markDirty(true);
                            setFollow(false);
                          }}
                          slotProps={{
                            htmlInput: { min: analysis.segments[selected - 1]?.end || 0, max: endValue, step: 0.01 },
                          }}
                        />
                        <TextField
                          type="number"
                          label="结束（秒）"
                          value={endDraft}
                          error={timingDraft && !timingValid}
                          onChange={(event) => {
                            setEndDraft(event.target.value);
                            markDirty(true);
                            setFollow(false);
                          }}
                          slotProps={{
                            htmlInput: {
                              min: startValue,
                              max: analysis.segments[selected + 1]?.start ?? analysis.duration,
                              step: 0.01,
                            },
                          }}
                        />
                      </fieldset>
                      {timingDraft && (
                        <Stack spacing={1} sx={{ mt: 1 }}>
                          {!timingValid && (
                            <Typography color="error" variant="caption">
                              起止时间需递增、位于歌曲内且不与相邻片段重叠。
                            </Typography>
                          )}
                          <Stack direction="row" spacing={1}>
                            <Button
                              disabled={pending || !timingValid}
                              onClick={() => edit({ start: startValue, end: endValue })}
                            >
                              应用起止时间
                            </Button>
                            <Button
                              disabled={pending}
                              onClick={() => {
                                setStartDraft(String(segment.start));
                                setEndDraft(String(segment.end));
                              }}
                            >
                              还原起止时间
                            </Button>
                          </Stack>
                        </Stack>
                      )}
                      <Stack direction="row" sx={{ gap: 1, flexWrap: "wrap", my: 1 }}>
                        <Button
                          disabled={pending || timingDraft || time <= segment.start + 0.1 || time >= segment.end - 0.1}
                          onClick={() => {
                            change({
                              ...analysis,
                              segments: [
                                ...analysis.segments.slice(0, selected),
                                { ...segment, end: time, reviewed: true },
                                { ...segment, start: time, reviewed: true },
                                ...analysis.segments.slice(selected + 1),
                              ],
                            });
                            setLoop(false);
                          }}
                        >
                          在播放位置拆分
                        </Button>
                        <Button
                          disabled={pending || timingDraft || selected === 0}
                          onClick={() => {
                            const previous = analysis.segments[selected - 1];
                            change({
                              ...analysis,
                              segments: [
                                ...analysis.segments.slice(0, selected - 1),
                                { ...previous, end: segment.end, reviewed: true },
                                ...analysis.segments.slice(selected + 1),
                              ],
                            });
                            setSelected(selected - 1);
                            scrollSegment(selected - 1);
                            markDirty(true);
                            setLoop(false);
                          }}
                        >
                          并入前一和弦
                        </Button>
                      </Stack>
                      {!!segment.alternatives?.length && (
                        <Typography variant="body2" color="text.secondary">
                          其他候选：
                          {segment.alternatives
                            .map((item) => `${chordLabel(item)} ${Math.round(item.confidence * 100)}%`)
                            .join(" / ")}
                        </Typography>
                      )}
                    </>
                  )}
                </>
              ) : (
                <Typography>在时间轴选择一个和声片段。</Typography>
              )}
            </div>

            <div className="panel harmony-segments">
              <div className="harmony-progression-heading">
                <Typography variant="h6">歌曲进行</Typography>
                <FormControlLabel
                  label="显示模型名称"
                  control={<Switch size="small" checked={showModelNames} onChange={(_, checked) => setShowModelNames(checked)} />}
                />
              </div>
              <div
                className="song-segment-list"
                ref={progressionScroll}
                tabIndex={0}
                aria-label={`歌曲进行，共 ${analysis.segments.length} 个和弦`}
                onWheel={() => setFollow(false)}
                onTouchStart={() => setFollow(false)}
                onKeyDown={(event) => {
                  if (["ArrowDown", "ArrowUp", "PageDown", "PageUp", "Home", "End"].includes(event.key)) setFollow(false);
                }}
              >
                <div className="song-segment-spacer" style={{ height: progression.getTotalSize() }}>
                  {progression.getVirtualItems().map(({ key, index: visibleIndex, start }) => {
                    const index = visibleIndices[visibleIndex];
                    const item = analysis.segments[index];
                    const lyrics = alignedCues.filter((cue) => cue.start < item.end && cue.end > item.start);
                    const otherChords = concealed ? [] : otherChordsAt((item.start + item.end) / 2, chordLabel(item));
                    return (
                      <button
                        key={key}
                        data-index={visibleIndex}
                        ref={progression.measureElement}
                        style={{ transform: `translateY(${start}px)` }}
                        className={`song-segment-row ${index === selected ? "selected" : ""} ${
                          index === currentIndex ? "playing" : ""
                        }`}
                        onClick={() => selectSegment(index)}
                      >
                        <span>{formatTime(item.start)}</span>
                        <span className="harmony-row-chord">
                          <strong>{quiz ? "?" : chordLabel(item)}</strong>
                          {!!otherChords.length && <span className="harmony-comparison-label">备选和弦</span>}
                        </span>
                        <span className="harmony-row-context">
                          {lyrics.length ? (
                            <span className="harmony-row-lyric">
                              <CoveredLyrics
                                cues={lyrics}
                                start={item.start}
                                end={item.end}
                                project={project}
                                activeCue={currentCue}
                              />
                            </span>
                          ) : (
                            <span>
                              {alignedCues.length
                                ? "此处无对齐歌词"
                                : quiz
                                  ? "待听辨"
                                  : chordRoman(item, localHarmonyKey(analysisWithKey || analysis, item.start))}
                            </span>
                          )}
                          {!!otherChords.length && (
                            <span className="harmony-row-comparisons">
                              {otherChords.map(({ id, label }) => (
                                <span key={id} title={modelLabels[id]}>
                                  {showModelNames && `${modelLabels[id]}：`}
                                  <strong>{label}</strong>
                                </span>
                              ))}
                            </span>
                          )}
                        </span>
                        <small>
                          {item.reviewed
                            ? "已校正"
                            : analysis.method === "crema"
                              ? `置信值 ${Math.round(item.confidence * 100)}%`
                              : !analysis.method.startsWith("spectral-") ||
                                  item.quality === "N" ||
                                  item.confidence < SONG_HARMONY_MIN_CONFIDENCE
                                ? "待听审"
                                : `${Math.round(item.confidence * 100)}%`}
                        </small>
                      </button>
                    );
                  })}
                </div>
              </div>
            </div>
          </div>

          {!concealed && analysis.structure && (
            <StructureEditor
              key={assetId}
              analysis={analysis}
              assetId={assetId}
              revision={result!.revision}
              disabled={pending || !!result?.source_changed}
              draft={structureDraft}
              onDraft={(draft) => {
                setStructureDraft(draft);
                if (draft) markDirty(true);
              }}
              onApply={async (correction) => {
                const value = { ...analysis, structure_correction: correction };
                if (correction.confirmed) await save(value);
                else change(value);
              }}
            />
          )}

          <Stack direction="row" sx={{ gap: 1, mb: 2, flexWrap: "wrap" }}>
            <Typography role="status">
              {analysis.segments.some((item) => !item.reviewed)
                ? `${analysis.segments.filter((item) => !item.reviewed).length} 段待复核`
                : "和声复核完成"}
            </Typography>
            <Button
              disabled={pending || !analysis.segments.some((item) => !item.reviewed)}
              onClick={() => {
                const next = nextReviewIndex(analysis.segments, selected);
                if (next >= 0) selectSegment(next);
              }}
            >
              下一待复核
            </Button>
            <Button disabled={pending || !segment || (!!segment.reviewed && !timingDraft)} onClick={confirmReview}>
              确认并到下一待复核
            </Button>
          </Stack>

          <div className="panel harmony-actions">
            <Stack direction="row" sx={{ gap: 1, flexWrap: "wrap" }}>
              <Button disabled={pending || timingDraft || !undo.current.length} onClick={() => restore()}>
                撤销
              </Button>
              <Button disabled={pending || timingDraft || !redo.current.length} onClick={() => restore(true)}>
                重做
              </Button>
              <Button
                variant="contained"
                disabled={pending || result?.source_changed || (!dirty.current && !timingDraft)}
                onClick={async () => {
                  try {
                    await save();
                  } catch (cause) {
                    setError((cause as Error).message);
                  }
                }}
              >
                保存校正
              </Button>
              <Button
                disabled={pending}
                onClick={() =>
                  void exportSnapshot((value) =>
                    download(new Blob([songHarmonyMidi(value.segments, value.duration)], { type: "audio/midi" }), "mid"),
                  )
                }
              >
                保存并导出歌曲和弦 MIDI
              </Button>
              <Button
                disabled={pending || result?.source_changed}
                onClick={() => void exportSnapshot((_, revision) => downloadSongAnalysis(assetId, revision))}
              >
                保存并导出歌曲分析包
              </Button>
              <Button
                disabled={pending}
                onClick={() =>
                  void exportSnapshot((value) =>
                    download(new Blob([JSON.stringify(value, null, 2)], { type: "application/json" }), "json"),
                  )
                }
              >
                保存并导出分析 JSON
              </Button>
              {structure ? (
                <Typography variant="body2">
                  功能谱使用{analysis.structure_correction ? "人工校正" : "模型估计"}的歌曲小节；模型结果仍需试听核对。
                </Typography>
              ) : (
                <>
                  <TextField
                    size="small"
                    type="number"
                    label="功能谱 BPM"
                    value={scoreBpm}
                    sx={{ width: 130 }}
                    slotProps={{ htmlInput: { min: 40, max: 240 } }}
                    onChange={(event) => setScoreBpm(event.target.value)}
                  />
                  <TextField
                    size="small"
                    type="number"
                    label="每小节拍数"
                    value={scoreBeats}
                    sx={{ width: 130 }}
                    slotProps={{ htmlInput: { min: 2, max: 12 } }}
                    onChange={(event) => setScoreBeats(Number(event.target.value))}
                  />
                  <TextField
                    size="small"
                    type="number"
                    label="首小节起点（秒）"
                    value={scoreOffset}
                    sx={{ width: 155 }}
                    slotProps={{ htmlInput: { min: 0, step: 0.1 } }}
                    onChange={(event) => setScoreOffset(Number(event.target.value))}
                  />
                </>
              )}
              <Button
                disabled={pending || !analysis.segments.length}
                onClick={() =>
                  void exportSnapshot((value) => {
                    const bars = leadSheetBars(value, project.cues, Number(scoreBpm), scoreBeats, scoreOffset, project.singers);
                    download(new Blob([leadSheetSvg(bars)], { type: "image/svg+xml" }), "svg", "score");
                  })
                }
              >
                导出功能谱 SVG
              </Button>
              <Button
                disabled={pending}
                onClick={() =>
                  void exportSnapshot((value) => {
                    const bars = leadSheetBars(value, project.cues, Number(scoreBpm), scoreBeats, scoreOffset, project.singers);
                    download(new Blob([leadSheetPrint(bars)], { type: "text/html" }), "html", "score-print");
                  })
                }
              >
                导出可打印谱面
              </Button>
              <Button
                disabled={pending || concealed}
                onClick={() =>
                  void exportSnapshot((value) => {
                    const bars = leadSheetBars(value, project.cues, Number(scoreBpm), scoreBeats, scoreOffset, project.singers);
                    download(
                      new Blob([chordPro(asset.title || "歌曲", value, bars, displayTranspose, capo)], {
                        type: "text/plain;charset=utf-8",
                      }),
                      "cho",
                      "chordpro",
                    );
                  })
                }
              >
                导出 ChordPro
              </Button>
              <Button
                disabled={pending}
                onClick={() => {
                  if (!dirty.current || window.confirm("重新载入会放弃未保存的校正，继续吗？")) void load();
                }}
              >
                重新载入
              </Button>
            </Stack>
            <Typography variant="caption" color="text.secondary">
              有结构化结果时功能谱使用同一组小节；人工校正需确认后使用。没有结构时按填写的 BPM、拍数与起点划分。打印版可打开后使用浏览器打印。MIDI 保留每段的实际起止时间与空白段，便于导入 DAW 对照原曲。
            </Typography>
          </div>
        </>
      )}

      {!analysis && !pending && result && (
        <div className="panel harmony-empty">
          <Typography variant="h6">从这首歌的和声开始</Typography>
          <Typography>点击“分析歌曲”生成和弦时间轴。已有伴奏可减少主唱旋律干扰；也可以直接分析原曲。</Typography>
        </div>
      )}
    </section>
  );
}
// #endregion

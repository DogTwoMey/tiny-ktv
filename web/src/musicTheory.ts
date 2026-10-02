export const noteNames = ["C", "C♯", "D", "E♭", "E", "F", "F♯", "G", "A♭", "A", "B♭", "B"];
export type ScaleMode = "major" | "minor";
const scales = { major: [0, 2, 4, 5, 7, 9, 11], minor: [0, 2, 3, 5, 7, 8, 10] };

export type ChordQuality = "maj" | "min" | "7" | "maj7" | "min7" | "dim" | "sus2" | "sus4" | "other" | "N";
export interface HarmonyKey { root: number; mode: ScaleMode; confidence: number; reviewed?: boolean }
export interface MeterSection { start: number; numerator: number; denominator: 4 }
export interface ChordCandidate { root: number | null; quality: ChordQuality; confidence: number; symbol?: string | null; pitches?: number[]; bass?: number | null }
export interface HarmonySegment extends ChordCandidate {
  start: number;
  end: number;
  alternatives?: ChordCandidate[];
  reviewed?: boolean;
}
export interface HarmonyBar { start: number; end: number; beats: number; bpm: number; complete: boolean; quarter_beats_per_bar?: number | null; key: HarmonyKey | null; pattern: number[] }
export interface StructureCorrection {
  version: 1; revision: number; beats: number[]; meter_sections: MeterSection[];
  local_keys: { start: number; end: number; key: HarmonyKey }[]; confirmed: boolean; bars: HarmonyBar[];
}
export function effectiveStructure(analysis: SongHarmony) {
  const correction = analysis.structure_correction;
  return correction && analysis.structure ? { ...analysis.structure, beats: correction.beats, bars: correction.bars, meter_sections: correction.meter_sections } : analysis.structure;
}
export interface SongHarmony {
  version: number;
  duration: number;
  hop_seconds: number;
  key: HarmonyKey | null;
  segments: HarmonySegment[];
  chroma: { time: number; values: number[] }[];
  method: string;
  warnings: string[];
  source?: { kind: string; label: string };
  backend?: string | null;
  structure_correction?: StructureCorrection | null;
  structure?: {
    version: number;
    beats: number[];
    bars: { start: number; end: number; beats: number; bpm: number; complete: boolean; quarter_beats_per_bar?: number | null; key: HarmonyKey | null; pattern: number[] }[];
    meter_sections?: MeterSection[];
    melody_source: "vocals" | "unavailable";
    melody_coverage: number;
    raw_beats?: number[];
    raw_chords?: HarmonySegment[];
    decoded_chords?: HarmonySegment[];
    pitch_trace?: { time: number; hz: number | null; periodicity: number; reliable: boolean }[];
    evidence?: {
      device: "cuda" | "cpu";
      models: { name: string; version?: string | null; device: "cuda" | "cpu"; method: string; weights: { name: string; sha256: string }[] }[];
      scores: { target: "raw_chords" | "decoded_chords" | "local_keys" | "pitch_trace" | "bar_patterns"; score_type: string; direction: "higher_is_stronger"; calibrated: false; is_probability: false }[];
      raw_chord_hop_seconds: number;
      raw_chord_sample_stride: number;
      pitch_hop_seconds: number;
      pitch_sample_stride: number;
    } | null;
    method: string;
  } | null;
}

export function localHarmonyKey(analysis: SongHarmony, time: number): HarmonyKey | null {
  const local = effectiveStructure(analysis)?.bars.find((bar) => bar.start <= time && time < bar.end)?.key;
  if (local?.reviewed) return local;
  if (analysis.key?.reviewed) return analysis.key;
  return local ?? analysis.key;
}

export function barMeterLabel(bar: { beats: number; complete: boolean; quarter_beats_per_bar?: number | null }): string {
  return bar.quarter_beats_per_bar ? `${bar.quarter_beats_per_bar}/4${bar.complete ? "" : "（不足一小节）"}` : `重拍候选 · ${bar.beats}拍`;
}

export const SONG_HARMONY_MIN_CONFIDENCE = 0.77;
const chordIntervals = {
  maj: [0, 4, 7], min: [0, 3, 7], "7": [0, 4, 7, 10], maj7: [0, 4, 7, 11],
  min7: [0, 3, 7, 10], dim: [0, 3, 6], sus2: [0, 2, 7], sus4: [0, 5, 7], N: [],
};
const chordSuffixes = { maj: "", min: "m", "7": "7", maj7: "maj7", min7: "m7", dim: "dim", sus2: "sus2", sus4: "sus4", N: "" };
const romanDegrees = ["I", "II", "III", "IV", "V", "VI", "VII"];

// Check pitch classes before indexing the note and interval tables.
function validRoot(root: number | null): root is number {
  return root !== null && Number.isInteger(root) && root >= 0 && root < 12;
}

// Name the estimated chord independently of its audition confidence.
export function chordLabel(segment: ChordCandidate): string {
  if (segment.symbol) return segment.symbol === "N" ? "/" : segment.symbol;
  if (segment.quality === "other") return "/";
  if (!validRoot(segment.root) || segment.quality === "N" || !Object.hasOwn(chordIntervals, segment.quality)) return "/";
  return noteNames[segment.root] + chordSuffixes[segment.quality] + (segment.bass === null || segment.bass === undefined ? "" : `/${noteNames[segment.bass]}`);
}

export function sharedChordCharacters(current: string, candidate: string): number {
  if (current === "/" || candidate === "/") return 0;
  const remaining = Array.from(current);
  let matches = 0;
  for (const character of candidate) {
    const index = remaining.indexOf(character);
    if (index < 0) continue;
    remaining.splice(index, 1);
    matches++;
  }
  return matches;
}

// Voice an identified chord in root position for comparison with the recording.
export function chordNotes(segment: ChordCandidate): number[] {
  if (!validRoot(segment.root)) return [];
  if (segment.pitches?.length) return [...(segment.bass === null || segment.bass === undefined ? [] : [36 + segment.bass]),
    ...segment.pitches.map((pitch) => 48 + pitch)];
  if (segment.quality === "other") return [];
  const root = segment.root;
  return [...(segment.bass === null || segment.bass === undefined ? [] : [36 + segment.bass]), ...(Object.hasOwn(chordIntervals, segment.quality) ? chordIntervals[segment.quality] : []).map((interval) => 48 + root + interval)];
}

// Describe scale degree and chord spelling without asserting harmonic function.
export function chordRoman(segment: ChordCandidate, key: HarmonyKey | null): string {
  if (segment.quality === "other") return "—";
  if (!key || !validRoot(key.root) || !validRoot(segment.root) || !Object.hasOwn(scales, key.mode) || segment.quality === "N" || !Object.hasOwn(chordIntervals, segment.quality))
    return "—";
  const scale = scales[key.mode];
  const relativeRoot = (segment.root - key.root + 12) % 12;
  let degree = scale.indexOf(relativeRoot), accidental = "";
  if (degree < 0) {
    // NOTE: A pitch-class estimate cannot distinguish enharmonic spellings.
    if (relativeRoot === 6 || (key.mode === "minor" && [4, 9, 11].includes(relativeRoot))) {
      degree = scale.findIndex((note) => (note + 1) % 12 === relativeRoot);
      accidental = "♯";
    } else {
      degree = scale.findIndex((note) => (note + 11) % 12 === relativeRoot);
      accidental = "♭";
    }
  }
  if (key.mode === "minor" && relativeRoot === 11 && segment.quality === "dim") accidental = "";
  const minorThird = ["min", "min7", "dim"].includes(segment.quality);
  const numeral = minorThird ? romanDegrees[degree].toLowerCase() : romanDegrees[degree];
  const suffix = { maj: "", min: "", "7": "7", maj7: "maj7", min7: "7", dim: "°", sus2: "sus2", sus4: "sus4" }[segment.quality];
  const label = accidental + numeral + suffix;
  const pitches = chordIntervals[segment.quality].map((interval) => (relativeRoot + interval) % 12);
  if (pitches.every((note) => scale.includes(note))) return label;
  if (key.mode === "minor" && ((relativeRoot === 7 && ["maj", "7"].includes(segment.quality)) || (relativeRoot === 11 && segment.quality === "dim")))
    return label + "（升导音）";
  const parallel = scales[key.mode === "major" ? "minor" : "major"];
  return label + (pitches.every((note) => parallel.includes(note)) ? "（同主音借用可能）" : "（非调内）");
}

// Locate a half-open segment in a sorted, non-overlapping song timeline.
export function activeSegmentIndex(segments: readonly HarmonySegment[], time: number): number {
  if (!Number.isFinite(time)) return -1;
  let low = 0, high = segments.length;
  while (low < high) {
    const middle = (low + high) >>> 1;
    if (segments[middle].start <= time) low = middle + 1;
    else high = middle;
  }
  const index = low - 1;
  return index >= 0 && time < segments[index].end ? index : -1;
}

// Encode a Standard MIDI File delta time within its four-byte limit.
function midiVariable(value: number): number[] {
  const bytes = [value & 127];
  while ((value = Math.floor(value / 128)) > 0) bytes.unshift((value & 127) | 128);
  return bytes;
}

// Write one track with a fixed tick division and explicit chunk length.
function midiFile(track: number[]): Uint8Array<ArrayBuffer> {
  return new Uint8Array([77, 84, 104, 100, 0, 0, 0, 6, 0, 0, 0, 1, 1, 224,
    77, 84, 114, 107, (track.length >>> 24) & 255, (track.length >>> 16) & 255,
    (track.length >>> 8) & 255, track.length & 255, ...track]);
}

// Preserve song seconds and silent intervals; 120 BPM is only a time encoding.
export function songHarmonyMidi(segments: readonly HarmonySegment[], duration: number): Uint8Array<ArrayBuffer> {
  const endTick = Math.round(duration * 960);
  if (!Number.isFinite(duration) || duration <= 0 || endTick > 0x0fffffff || segments.length > 100_000)
    throw new Error("歌曲时长或和弦时间轴无效");
  const track = [0, 0xff, 0x51, 3, 7, 161, 32, 0, 0xc0, 0];
  let tick = 0, previousEnd = 0;
  for (const segment of segments) {
    if (!Number.isFinite(segment.start) || !Number.isFinite(segment.end) || segment.start < previousEnd || segment.end <= segment.start || segment.end > duration)
      throw new Error("和弦时间必须按先后排列，并处于歌曲时长内");
    previousEnd = segment.end;
    const notes = chordNotes(segment), start = Math.round(segment.start * 960), end = Math.round(segment.end * 960);
    if (!notes.length || start === end) continue;
    for (const note of notes) {
      track.push(...midiVariable(start - tick), 0x90, note, 76);
      tick = start;
    }
    for (const note of notes) {
      track.push(...midiVariable(end - tick), 0x80, note, 0);
      tick = end;
    }
  }
  track.push(...midiVariable(endTick - tick), 0xff, 0x2f, 0);
  return midiFile(track);
}

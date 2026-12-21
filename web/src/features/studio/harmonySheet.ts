import { cueText, singerLabel } from "../../lyrics";
import {
  activeSegmentIndex,
  barMeterLabel,
  chordLabel,
  chordNotes,
  effectiveStructure,
  noteNames,
  type ChordCandidate,
  type HarmonySegment,
  type SongHarmony,
} from "../../musicTheory";
import type { Cue, Project } from "../../types";

// #region Chord Editing & Model Comparison
export const extensions: Record<string, { suffix: string; intervals: number[] }> = {
  "9": { suffix: "9", intervals: [0, 4, 7, 10, 2] },
  maj9: { suffix: "maj9", intervals: [0, 4, 7, 11, 2] },
  min9: { suffix: "m9", intervals: [0, 3, 7, 10, 2] },
  "6": { suffix: "6", intervals: [0, 4, 7, 9] },
  min6: { suffix: "m6", intervals: [0, 3, 7, 9] },
  dim7: { suffix: "dim7", intervals: [0, 3, 6, 9] },
  aug: { suffix: "aug", intervals: [0, 4, 8] },
};

// Apply a semantic root/quality/bass edit to a chord segment and mark it reviewed.
export function editChord(
  segment: HarmonySegment,
  root: number | null,
  quality: string,
  bass = segment.bass ?? null,
): HarmonySegment {
  if (quality === "N") {
    return { ...segment, root: null, quality: "N", bass: null, pitches: [], symbol: null, reviewed: true };
  }
  if (root === null || !Number.isInteger(root) || root < 0 || root > 11) throw new Error("和弦根音无效");
  if (bass !== null && (!Number.isInteger(bass) || bass < 0 || bass > 11)) throw new Error("和弦低音无效");
  const extension = extensions[quality];
  if (extension) {
    return {
      ...segment,
      root,
      quality: "other",
      bass,
      symbol: noteNames[root] + extension.suffix + (bass === null ? "" : `/${noteNames[bass]}`),
      pitches: extension.intervals.map((interval) => (root + interval) % 12),
      reviewed: true,
    };
  }
  if (quality === "other") {
    if (root !== segment.root) throw new Error("请先选择可编辑的和弦性质");
    const base = segment.symbol?.split("/")[0];
    return {
      ...segment,
      bass,
      symbol: base ? base + (bass === null ? "" : `/${noteNames[bass]}`) : segment.symbol,
      reviewed: true,
    };
  }
  if (!["maj", "min", "7", "maj7", "min7", "dim", "sus2", "sus4"].includes(quality)) {
    throw new Error("和弦性质无效");
  }
  return {
    ...segment,
    root,
    quality: quality as HarmonySegment["quality"],
    bass,
    pitches: [],
    symbol: null,
    reviewed: true,
  };
}

function signature(chord: ChordCandidate | undefined) {
  if (!chord) return "gap";
  if (chord.quality === "N") return "N";
  return `${chord.root}:${chord.bass ?? chord.root}:${chordNotes(chord)
    .map((note) => note % 12)
    .sort((a, b) => a - b)
    .join(",")}:${chord.quality === "other" && !chord.pitches?.length ? chordLabel(chord) : ""}`;
}

export interface HarmonyDifference {
  start: number;
  end: number;
  model: string;
  kind: "label" | "boundary";
  label: string;
}

// Compute contiguous intervals where alternate harmony models disagree on chord label or boundary.
export function harmonyDifferences(
  current: HarmonySegment[],
  others: [string, HarmonySegment[]][],
  duration: number,
): HarmonyDifference[] {
  return others
    .flatMap(([model, segments]) => {
      const bounds = [
        ...new Set([
          0,
          duration,
          ...current.flatMap((s) => [s.start, s.end]),
          ...segments.flatMap((s) => [s.start, s.end]),
        ]),
      ]
        .filter((t) => t >= 0 && t <= duration)
        .sort((a, b) => a - b);
      const result: HarmonyDifference[] = [];
      for (let i = 0; i < bounds.length - 1; i++) {
        const start = bounds[i];
        const end = bounds[i + 1];
        const mid = (start + end) / 2;
        const a = current[activeSegmentIndex(current, mid)];
        const b = segments[activeSegmentIndex(segments, mid)];
        const labelDiff = signature(a) !== signature(b);
        const boundaryDiff = !!a && !!b && (Math.abs(a.start - b.start) > 0.05 || Math.abs(a.end - b.end) > 0.05);
        if (!labelDiff && !boundaryDiff) continue;
        const kind = labelDiff ? "label" : "boundary";
        const label = b ? chordLabel(b) : "无分析覆盖";
        const previous = result.at(-1);
        if (previous?.end === start && previous.kind === kind && previous.label === label) previous.end = end;
        else result.push({ start, end, kind, model, label });
      }
      return result;
    })
    .sort((a, b) => a.start - b.start || a.end - b.end);
}

// Splice a candidate chord into a target time range while trimming overlapping segments.
export function adoptChord(
  segments: HarmonySegment[],
  candidate: ChordCandidate,
  start: number,
  end: number,
): HarmonySegment[] {
  const outside = segments.flatMap((segment) => {
    if (segment.end <= start || segment.start >= end) return [segment];
    return [
      ...(segment.start < start ? [{ ...segment, end: start }] : []),
      ...(segment.end > end ? [{ ...segment, start: end }] : []),
    ];
  });
  return [...outside, { ...candidate, start, end, reviewed: true }].sort((a, b) => a.start - b.start);
}
// #endregion

// #region Transposition, Guitar Voicings & ChordPro Export
const roots = ["C", "C#", "D", "Eb", "E", "F", "F#", "G", "Ab", "A", "Bb", "B"];
const supportedSymbol = /^([A-G](?:#|b)?)(m|7|maj7|m7|dim|sus2|sus4|9|maj9|m9|6|m6|dim7|aug)?(?:\/([A-G](?:#|b)?))?$/;

// Format a chord in ASCII ChordPro notation with optional display transposition.
export function exchangeChord(chord: ChordCandidate, semitones = 0): string {
  if (!Number.isInteger(semitones) || Math.abs(semitones) > 24) throw new Error("显示移调范围无效。");
  if (chord.quality === "N") return "N.C.";
  const original = chordLabel(chord).replaceAll("♯", "#").replaceAll("♭", "b");
  const match = original.match(supportedSymbol);
  if (!match || chord.root === null) throw new Error(`交换格式暂不支持 ${original}；请保留分析 JSON。`);
  const root = roots[(chord.root + semitones + 24) % 12];
  return (
    root +
    (match[2] || "") +
    (chord.bass === null || chord.bass === undefined ? "" : `/${roots[(chord.bass + semitones + 24) % 12]}`)
  );
}

// Transpose a chord candidate for display or capo calculation without mutating saved data.
export function displayChord(chord: ChordCandidate, semitones = 0): ChordCandidate {
  if (!semitones) return chord;
  const symbol = exchangeChord(chord, semitones);
  return {
    ...chord,
    symbol: chord.quality === "N" ? "N" : symbol,
    root: chord.root === null ? null : (chord.root + semitones + 24) % 12,
    bass: chord.bass === null || chord.bass === undefined ? null : (chord.bass + semitones + 24) % 12,
    pitches: chord.pitches?.map((p) => (p + semitones + 24) % 12),
  };
}

export const guitarShapes: Record<string, (number | null)[]> = {
  C: [null, 3, 2, 0, 1, 0],
  D: [null, null, 0, 2, 3, 2],
  E: [0, 2, 2, 1, 0, 0],
  F: [1, 3, 3, 2, 1, 1],
  G: [3, 2, 0, 0, 0, 3],
  A: [null, 0, 2, 2, 2, 0],
  B: [null, 2, 4, 4, 4, 2],
  Am: [null, 0, 2, 2, 1, 0],
  Em: [0, 2, 2, 0, 0, 0],
  Dm: [null, null, 0, 2, 3, 1],
  Bm: [null, 2, 4, 4, 3, 2],
  Cm: [null, 3, 5, 5, 4, 3],
  Fm: [1, 3, 3, 1, 1, 1],
  Gm: [3, 5, 5, 3, 3, 3],
  C7: [null, 3, 2, 3, 1, 3],
  D7: [null, null, 0, 2, 1, 2],
  E7: [0, 2, 0, 1, 0, 0],
  G7: [3, 2, 0, 0, 0, 1],
  A7: [null, 0, 2, 0, 2, 0],
  B7: [null, 2, 1, 2, 0, 2],
};

export const guitarTuning = [40, 45, 50, 55, 59, 64];

// Look up a verified standard-tuning guitar fingering for a chord candidate.
export function guitarShape(chord: ChordCandidate) {
  const shape = guitarShapes[exchangeChord(chord)];
  if (!shape) return null;
  const actual = [...new Set(shape.flatMap((fret, i) => (fret === null ? [] : [(guitarTuning[i] + fret) % 12])))].sort(
    (a, b) => a - b,
  );
  const wanted = [...new Set(chordNotes(chord).map((n) => n % 12))].sort((a, b) => a - b);
  return actual.join() === wanted.join() ? shape : null;
}

const plain = (value: string) => {
  if (/[\[\]{}\\\r\n\x00-\x1f]/.test(value)) {
    throw new Error("ChordPro 文本含控制字符或格式保留符号；请先核对文本，或使用 JSON 导出。");
  }
  return value;
};

// Export song harmony and bar-grouped lyrics in ChordPro format.
export function chordPro(title: string, analysis: SongHarmony, bars: LeadSheetBar[], transpose = 0, capo = 0): string {
  if (!Number.isInteger(capo) || capo < 0 || capo > 12 || !Number.isInteger(transpose) || Math.abs(transpose) > 12) {
    throw new Error("显示移调或 Capo 无效。");
  }
  const lines = [
    `{title: ${plain(title)}}`,
    `{capo: ${capo}}`,
    `{x_biliktv_version: 1}`,
    `{x_biliktv_display_transpose: ${transpose}}`,
    `{comment: 和弦与歌词按小节汇总；原曲时间保存在 x_biliktv 字段。}`,
  ];
  if (analysis.key) {
    lines.push(`{key: ${roots[(analysis.key.root + transpose - capo + 24) % 12]}${analysis.key.mode === "minor" ? "m" : ""}}`);
  }
  for (const segment of analysis.segments) {
    lines.push(`{x_biliktv_segment: ${segment.start} ${segment.end} ${exchangeChord(segment)}}`);
  }
  let meter = "";
  for (const bar of bars) {
    const signature = bar.meter?.match(/^\d+\/4/)?.[0];
    if (signature && signature !== meter) {
      lines.push(`{time: ${signature}}`);
      meter = signature;
    }
    lines.push(`{x_biliktv_bar: ${bar.start} ${bar.end}}`, `{comment: 小节 ${bar.number} · 原曲 ${bar.start}–${bar.end} 秒}`);
    const chords = analysis.segments
      .filter((s) => s.start < bar.end && s.end > bar.start)
      .map((s) => exchangeChord(s, transpose - capo));
    lines.push(chords.map((c) => `[${c}]`).join(" "), ...bar.lyrics.map(plain), "");
  }
  return lines.join("\n") + "\n";
}
// #endregion

// #region Lead Sheet Measure Layout & Export
export interface LeadSheetBar {
  number: number;
  start: number;
  end: number;
  chords: string[];
  lyrics: string[];
  meter?: string;
  key?: string;
  source?: string;
  reviewed?: boolean;
}

// Map saved chord and lyric timelines onto structured or fixed-BPM measures.
export function leadSheetBars(
  analysis: SongHarmony,
  cues: Cue[],
  bpm: number,
  beats: number,
  offset = 0,
  singers?: Project["singers"],
): LeadSheetBar[] {
  const structure = effectiveStructure(analysis);
  if (analysis.structure_correction && !analysis.structure_correction.confirmed) {
    throw new Error("请先确认节拍校正用于谱面。");
  }
  if (
    !structure &&
    (!Number.isFinite(bpm) ||
      bpm < 40 ||
      bpm > 240 ||
      !Number.isInteger(beats) ||
      beats < 2 ||
      beats > 12 ||
      !Number.isFinite(offset) ||
      offset < 0 ||
      offset >= analysis.duration)
  ) {
    throw new Error("请填写 40–240 BPM、每小节 2–12 拍和有效起点。");
  }
  const length = (beats * 60) / bpm;
  const measures =
    structure?.bars ||
    Array.from({ length: Math.ceil((analysis.duration - offset) / length) }, (_, index) => ({
      start: offset + index * length,
      end: Math.min(analysis.duration, offset + (index + 1) * length),
    }));
  return measures.map((measure, index) => {
    const { start, end } = measure;
    const chords = analysis.segments
      .filter((item) => item.start < end && item.end > start)
      .map((item) => (item.quality === "N" ? "N" : chordLabel(item)));
    const bar = structure?.bars[index];
    return {
      number: index + 1,
      start,
      end,
      meter: bar ? barMeterLabel(bar) : `${beats}/4`,
      key: bar?.key ? `${noteNames[bar.key.root]} ${bar.key.mode}` : undefined,
      source: analysis.structure_correction ? "人工校正" : structure ? "模型结构（待听审）" : "固定 BPM",
      reviewed: bar?.key?.reviewed,
      chords: chords.filter((label, i) => i === 0 || label !== chords[i - 1]),
      lyrics: cues
        .filter((cue) => start <= cue.start && cue.start < end)
        .map((cue) => (cue.singer_id && singers ? `${singerLabel(cue, { singers, cues })}：${cueText(cue)}` : cueText(cue))),
    };
  });
}

const xml = (value: string) =>
  value.replaceAll("&", "&amp;").replaceAll("<", "&lt;").replaceAll(">", "&gt;").replaceAll('"', "&quot;");

const chunks = (value: string, size = 18) => {
  const chars = Array.from(value);
  return Array.from({ length: Math.ceil(chars.length / size) || 1 }, (_, i) =>
    chars.slice(i * size, (i + 1) * size).join(""),
  );
};

// Render a printable A4 landscape HTML rehearsal lead sheet.
export function leadSheetPrint(bars: LeadSheetBar[]): string {
  return `<!doctype html><html lang="zh-CN"><meta charset="utf-8"><title>排练功能谱</title><style>@page{size:A4 landscape;margin:10mm}body{font-family:"Microsoft YaHei",sans-serif;color:#20333c;margin:0;font-size:12pt}main{columns:4;column-gap:4mm}article{break-inside:avoid;border:1px solid #78909c;padding:3mm;margin-bottom:4mm;overflow-wrap:anywhere}h1{font-size:16pt}h2{font-size:12pt;margin:0}p{margin:2mm 0}.meta{font-size:9pt;color:#455a64}.chords{font-weight:bold;color:#24516a} @media screen{body{max-width:1400px;padding:20px;margin:auto}}</style><h1>排练功能谱</h1><main>${bars
    .map(
      (bar) =>
        `<article><h2>${bar.number} · ${xml(bar.meter || "")} · ${xml(bar.key || "")}</h2><p class="meta">${xml(
          bar.source || "",
        )} · ${bar.start}–${bar.end}s${bar.reviewed ? " · 已修订" : ""}</p><p class="chords">${xml(
          bar.chords.join(" · "),
        )}</p>${bar.lyrics.map((line) => `<p>${xml(line)}</p>`).join("")}</article>`,
    )
    .join("")}</main></html>`;
}

// Render a self-contained SVG rehearsal lead sheet of measure numbers, chords, and lyrics.
export function leadSheetSvg(bars: LeadSheetBar[]): string {
  const cellWidth = 280;
  const columns = 4;
  const padding = 24;
  let y = padding;
  const cells: string[] = [];
  for (let row = 0; row < bars.length; row += columns) {
    const group = bars.slice(row, row + columns);
    const height = Math.max(
      ...group.map((bar) => 64 + (chunks(bar.chords.join(" · ")).length + chunks(bar.lyrics.join(" / ")).length) * 22),
      90,
    );
    group.forEach((bar, column) => {
      const x = padding + column * cellWidth;
      const chordLines = chunks(bar.chords.join(" · "));
      const lyricLines = chunks(bar.lyrics.join(" / "));
      cells.push(`<rect x="${x}" y="${y}" width="${cellWidth}" height="${height}" fill="white" stroke="#78909c"/>`);
      cells.push(
        `<text x="${x + 12}" y="${y + 20}" fill="#607d8b" font-size="14">${bar.number} · ${xml(bar.meter || "")} · ${xml(
          bar.key || "",
        )}</text>`,
      );
      cells.push(
        `<text x="${x + 12}" y="${y + 40}" fill="#607d8b" font-size="12">${xml(bar.source || "")} · ${bar.start}–${
          bar.end
        }s${bar.reviewed ? " · 已修订" : ""}</text>`,
      );
      chordLines.forEach((line, i) =>
        cells.push(
          `<text x="${x + 12}" y="${y + 64 + i * 22}" fill="#24516a" font-weight="700" font-size="17">${xml(line)}</text>`,
        ),
      );
      lyricLines.forEach((line, i) =>
        cells.push(
          `<text x="${x + 12}" y="${y + 64 + (chordLines.length + i) * 22}" fill="#20333c" font-size="16">${xml(
            line,
          )}</text>`,
        ),
      );
    });
    y += height;
  }
  return `<svg xmlns="http://www.w3.org/2000/svg" width="${padding * 2 + columns * cellWidth}" height="${
    y + padding
  }" viewBox="0 0 ${padding * 2 + columns * cellWidth} ${
    y + padding
  }"><rect width="100%" height="100%" fill="white"/><g font-family="Noto Sans CJK SC, Microsoft YaHei, sans-serif">${cells.join(
    "",
  )}</g></svg>`;
}
// #endregion

import { chordLabel, chordNotes, type ChordCandidate, type SongHarmony } from "./musicTheory";
import type { LeadSheetBar } from "./leadSheet";

const roots = ["C", "C#", "D", "Eb", "E", "F", "F#", "G", "Ab", "A", "Bb", "B"];
const supportedSymbol = /^([A-G](?:#|b)?)(m|7|maj7|m7|dim|sus2|sus4|9|maj9|m9|6|m6|dim7|aug)?(?:\/([A-G](?:#|b)?))?$/;

export function exchangeChord(chord: ChordCandidate, semitones = 0): string {
  if (!Number.isInteger(semitones) || Math.abs(semitones) > 24) throw new Error("显示移调范围无效。");
  if (chord.quality === "N") return "N.C.";
  const original = chordLabel(chord).replaceAll("♯", "#").replaceAll("♭", "b");
  const match = original.match(supportedSymbol);
  if (!match || chord.root === null) throw new Error(`交换格式暂不支持 ${original}；请保留分析 JSON。`);
  const root = roots[(chord.root + semitones + 24) % 12];
  return root + (match[2] || "") + (chord.bass === null || chord.bass === undefined ? "" : `/${roots[(chord.bass + semitones + 24) % 12]}`);
}

export function displayChord(chord: ChordCandidate, semitones = 0): ChordCandidate {
  if (!semitones) return chord;
  const symbol = exchangeChord(chord, semitones);
  return { ...chord, symbol: chord.quality === "N" ? "N" : symbol,
    root: chord.root === null ? null : (chord.root + semitones + 24) % 12,
    bass: chord.bass === null || chord.bass === undefined ? null : (chord.bass + semitones + 24) % 12,
    pitches: chord.pitches?.map(p => (p + semitones + 24) % 12) };
}

export const guitarShapes: Record<string, (number | null)[]> = {
  C: [null, 3, 2, 0, 1, 0], D: [null, null, 0, 2, 3, 2], E: [0, 2, 2, 1, 0, 0],
  F: [1, 3, 3, 2, 1, 1], G: [3, 2, 0, 0, 0, 3], A: [null, 0, 2, 2, 2, 0], B: [null, 2, 4, 4, 4, 2],
  Am: [null, 0, 2, 2, 1, 0], Em: [0, 2, 2, 0, 0, 0], Dm: [null, null, 0, 2, 3, 1],
  Bm: [null, 2, 4, 4, 3, 2], Cm: [null, 3, 5, 5, 4, 3], Fm: [1, 3, 3, 1, 1, 1], Gm: [3, 5, 5, 3, 3, 3],
  C7: [null, 3, 2, 3, 1, 3], D7: [null, null, 0, 2, 1, 2], E7: [0, 2, 0, 1, 0, 0],
  G7: [3, 2, 0, 0, 0, 1], A7: [null, 0, 2, 0, 2, 0], B7: [null, 2, 1, 2, 0, 2],
};
export const guitarTuning = [40, 45, 50, 55, 59, 64];
export function guitarShape(chord: ChordCandidate) {
  const shape = guitarShapes[exchangeChord(chord)];
  if (!shape) return null;
  const actual = [...new Set(shape.flatMap((fret, i) => fret === null ? [] : [(guitarTuning[i] + fret) % 12]))].sort((a, b) => a - b);
  const wanted = [...new Set(chordNotes(chord).map(n => n % 12))].sort((a, b) => a - b);
  return actual.join() === wanted.join() ? shape : null;
}

const plain = (value: string) => {
  if (/[\[\]{}\\\r\n\x00-\x1f]/.test(value)) throw new Error("ChordPro 文本含控制字符或格式保留符号；请先核对文本，或使用 JSON 导出。");
  return value;
};
export function chordPro(title: string, analysis: SongHarmony, bars: LeadSheetBar[], transpose = 0, capo = 0): string {
  if (!Number.isInteger(capo) || capo < 0 || capo > 12 || !Number.isInteger(transpose) || Math.abs(transpose) > 12) throw new Error("显示移调或 Capo 无效。");
  const lines = [`{title: ${plain(title)}}`, `{capo: ${capo}}`, `{x_biliktv_version: 1}`, `{x_biliktv_display_transpose: ${transpose}}`,
    `{comment: 和弦与歌词按小节汇总；原曲时间保存在 x_biliktv 字段。}`];
  if (analysis.key) lines.push(`{key: ${roots[(analysis.key.root + transpose - capo + 24) % 12]}${analysis.key.mode === "minor" ? "m" : ""}}`);
  for (const segment of analysis.segments) lines.push(`{x_biliktv_segment: ${segment.start} ${segment.end} ${exchangeChord(segment)}}`);
  let meter = "";
  for (const bar of bars) {
    const signature = bar.meter?.match(/^\d+\/4/)?.[0];
    if (signature && signature !== meter) { lines.push(`{time: ${signature}}`); meter = signature; }
    lines.push(`{x_biliktv_bar: ${bar.start} ${bar.end}}`, `{comment: 小节 ${bar.number} · 原曲 ${bar.start}–${bar.end} 秒}`);
    const chords = analysis.segments.filter(s => s.start < bar.end && s.end > bar.start).map(s => exchangeChord(s, transpose - capo));
    lines.push(chords.map(c => `[${c}]`).join(" "), ...bar.lyrics.map(plain), "");
  }
  return lines.join("\n") + "\n";
}

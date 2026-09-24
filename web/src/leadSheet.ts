import { chordLabel, type SongHarmony } from "./musicTheory";
import { cueText, singerLabel } from "./lyrics";
import type { Cue, Project } from "./types";

export interface LeadSheetBar { number: number; start: number; end: number; chords: string[]; lyrics: string[] }

// Map the saved chord and lyric timelines to user-specified measures.
export function leadSheetBars(analysis: SongHarmony, cues: Cue[], bpm: number, beats: number, offset = 0, singers?: Project["singers"]): LeadSheetBar[] {
  if (!Number.isFinite(bpm) || bpm < 40 || bpm > 240 || !Number.isInteger(beats) || beats < 2 || beats > 12 ||
      !Number.isFinite(offset) || offset < 0 || offset >= analysis.duration) throw new Error("请填写 40–240 BPM、每小节 2–12 拍和有效起点。");
  const length = beats * 60 / bpm;
  const count = Math.ceil((analysis.duration - offset) / length);
  return Array.from({ length: count }, (_, index) => {
    const start = offset + index * length, end = Math.min(analysis.duration, start + length);
    const chords = analysis.segments.filter(item => item.start < end && item.end > start)
      .map(chordLabel).filter(label => label !== "N");
    return { number: index + 1, start, end, chords: chords.filter((label, i) => i === 0 || label !== chords[i - 1]),
      lyrics: cues.filter(cue => start <= cue.start && cue.start < end).map(cue =>
        cue.singer_id && singers ? `${singerLabel(cue, { singers })}：${cueText(cue)}` : cueText(cue)) };
  });
}

const xml = (value: string) => value.replaceAll("&", "&amp;").replaceAll("<", "&lt;").replaceAll(">", "&gt;").replaceAll('"', "&quot;");
const chunks = (value: string, size = 18) => {
  const chars = Array.from(value);
  return Array.from({ length: Math.ceil(chars.length / size) || 1 }, (_, i) => chars.slice(i * size, (i + 1) * size).join(""));
};

// Export only measure numbers, chords and lyric text as a self-contained score.
export function leadSheetSvg(bars: LeadSheetBar[]): string {
  const cellWidth = 280, columns = 4, padding = 24;
  let y = padding;
  const cells: string[] = [];
  for (let row = 0; row < bars.length; row += columns) {
    const group = bars.slice(row, row + columns);
    const height = Math.max(...group.map(bar => 42 + (chunks(bar.chords.join(" · ")).length + chunks(bar.lyrics.join(" / ")).length) * 22), 90);
    group.forEach((bar, column) => {
      const x = padding + column * cellWidth;
      const chordLines = chunks(bar.chords.join(" · "));
      const lyricLines = chunks(bar.lyrics.join(" / "));
      cells.push(`<rect x="${x}" y="${y}" width="${cellWidth}" height="${height}" fill="white" stroke="#78909c"/>`);
      cells.push(`<text x="${x + 12}" y="${y + 20}" fill="#607d8b" font-size="14">${bar.number}</text>`);
      chordLines.forEach((line, i) => cells.push(`<text x="${x + 12}" y="${y + 44 + i * 22}" fill="#24516a" font-weight="700" font-size="17">${xml(line)}</text>`));
      lyricLines.forEach((line, i) => cells.push(`<text x="${x + 12}" y="${y + 44 + (chordLines.length + i) * 22}" fill="#20333c" font-size="16">${xml(line)}</text>`));
    });
    y += height;
  }
  return `<svg xmlns="http://www.w3.org/2000/svg" width="${padding * 2 + columns * cellWidth}" height="${y + padding}" viewBox="0 0 ${padding * 2 + columns * cellWidth} ${y + padding}"><rect width="100%" height="100%" fill="white"/><g font-family="Noto Sans CJK SC, Microsoft YaHei, sans-serif">${cells.join("")}</g></svg>`;
}

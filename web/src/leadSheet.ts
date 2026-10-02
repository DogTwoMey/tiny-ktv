import { chordLabel, effectiveStructure, barMeterLabel, noteNames, type SongHarmony } from "./musicTheory";
import { cueText, singerLabel } from "./lyrics";
import type { Cue, Project } from "./types";

export interface LeadSheetBar { number: number; start: number; end: number; chords: string[]; lyrics: string[]; meter?: string; key?: string; source?: string; reviewed?: boolean }

// Map the saved chord and lyric timelines to user-specified measures.
export function leadSheetBars(analysis: SongHarmony, cues: Cue[], bpm: number, beats: number, offset = 0, singers?: Project["singers"]): LeadSheetBar[] {
  const structure = effectiveStructure(analysis);
  if (analysis.structure_correction && !analysis.structure_correction.confirmed) throw new Error("请先确认节拍校正用于谱面。");
  if (!structure && (!Number.isFinite(bpm) || bpm < 40 || bpm > 240 || !Number.isInteger(beats) || beats < 2 || beats > 12 ||
      !Number.isFinite(offset) || offset < 0 || offset >= analysis.duration)) throw new Error("请填写 40–240 BPM、每小节 2–12 拍和有效起点。");
  const length = beats * 60 / bpm;
  const measures = structure?.bars || Array.from({ length: Math.ceil((analysis.duration - offset) / length) }, (_, index) => ({ start: offset + index * length, end: Math.min(analysis.duration, offset + (index + 1) * length) }));
  return measures.map((measure, index) => {
    const { start, end } = measure;
    const chords = analysis.segments.filter(item => item.start < end && item.end > start)
      .map(item => item.quality === "N" ? "N" : chordLabel(item));
    const bar = structure?.bars[index];
    return { number: index + 1, start, end, meter: bar ? barMeterLabel(bar) : `${beats}/4`,
      key: bar?.key ? `${noteNames[bar.key.root]} ${bar.key.mode}` : undefined,
      source: analysis.structure_correction ? "人工校正" : structure ? "模型结构（待听审）" : "固定 BPM",
      reviewed: bar?.key?.reviewed, chords: chords.filter((label, i) => i === 0 || label !== chords[i - 1]),
      lyrics: cues.filter(cue => start <= cue.start && cue.start < end).map(cue =>
        cue.singer_id && singers ? `${singerLabel(cue, { singers })}：${cueText(cue)}` : cueText(cue)) };
  });
}

export function leadSheetPrint(bars: LeadSheetBar[]): string {
  return `<!doctype html><html lang="zh-CN"><meta charset="utf-8"><title>排练功能谱</title><style>@page{size:A4 landscape;margin:10mm}body{font-family:"Microsoft YaHei",sans-serif;color:#20333c;margin:0;font-size:12pt}main{columns:4;column-gap:4mm}article{break-inside:avoid;border:1px solid #78909c;padding:3mm;margin-bottom:4mm;overflow-wrap:anywhere}h1{font-size:16pt}h2{font-size:12pt;margin:0}p{margin:2mm 0}.meta{font-size:9pt;color:#455a64}.chords{font-weight:bold;color:#24516a} @media screen{body{max-width:1400px;padding:20px;margin:auto}}</style><h1>排练功能谱</h1><main>${bars.map(bar => `<article><h2>${bar.number} · ${xml(bar.meter || "")} · ${xml(bar.key || "")}</h2><p class="meta">${xml(bar.source || "")} · ${bar.start}–${bar.end}s${bar.reviewed ? " · 已修订" : ""}</p><p class="chords">${xml(bar.chords.join(" · "))}</p>${bar.lyrics.map(line => `<p>${xml(line)}</p>`).join("")}</article>`).join("")}</main></html>`;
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
    const height = Math.max(...group.map(bar => 64 + (chunks(bar.chords.join(" · ")).length + chunks(bar.lyrics.join(" / ")).length) * 22), 90);
    group.forEach((bar, column) => {
      const x = padding + column * cellWidth;
      const chordLines = chunks(bar.chords.join(" · "));
      const lyricLines = chunks(bar.lyrics.join(" / "));
      cells.push(`<rect x="${x}" y="${y}" width="${cellWidth}" height="${height}" fill="white" stroke="#78909c"/>`);
      cells.push(`<text x="${x + 12}" y="${y + 20}" fill="#607d8b" font-size="14">${bar.number} · ${xml(bar.meter || "")} · ${xml(bar.key || "")}</text>`);
      cells.push(`<text x="${x + 12}" y="${y + 40}" fill="#607d8b" font-size="12">${xml(bar.source || "")} · ${bar.start}–${bar.end}s${bar.reviewed ? " · 已修订" : ""}</text>`);
      chordLines.forEach((line, i) => cells.push(`<text x="${x + 12}" y="${y + 64 + i * 22}" fill="#24516a" font-weight="700" font-size="17">${xml(line)}</text>`));
      lyricLines.forEach((line, i) => cells.push(`<text x="${x + 12}" y="${y + 64 + (chordLines.length + i) * 22}" fill="#20333c" font-size="16">${xml(line)}</text>`));
    });
    y += height;
  }
  return `<svg xmlns="http://www.w3.org/2000/svg" width="${padding * 2 + columns * cellWidth}" height="${y + padding}" viewBox="0 0 ${padding * 2 + columns * cellWidth} ${y + padding}"><rect width="100%" height="100%" fill="white"/><g font-family="Noto Sans CJK SC, Microsoft YaHei, sans-serif">${cells.join("")}</g></svg>`;
}

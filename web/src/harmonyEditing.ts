import { activeSegmentIndex, chordLabel, chordNotes, noteNames, type ChordCandidate, type HarmonySegment } from "./musicTheory";

export const extensions: Record<string, { suffix: string; intervals: number[] }> = {
  "9": { suffix: "9", intervals: [0, 4, 7, 10, 2] }, maj9: { suffix: "maj9", intervals: [0, 4, 7, 11, 2] },
  min9: { suffix: "m9", intervals: [0, 3, 7, 10, 2] }, "6": { suffix: "6", intervals: [0, 4, 7, 9] },
  min6: { suffix: "m6", intervals: [0, 3, 7, 9] }, dim7: { suffix: "dim7", intervals: [0, 3, 6, 9] }, aug: { suffix: "aug", intervals: [0, 4, 8] },
};
export function editChord(segment: HarmonySegment, root: number | null, quality: string, bass = segment.bass ?? null): HarmonySegment {
  if (quality === "N") return { ...segment, root: null, quality: "N", bass: null, pitches: [], symbol: null, reviewed: true };
  if (root === null || !Number.isInteger(root) || root < 0 || root > 11) throw new Error("和弦根音无效");
  if (bass !== null && (!Number.isInteger(bass) || bass < 0 || bass > 11)) throw new Error("和弦低音无效");
  const extension = extensions[quality];
  if (extension) return { ...segment, root, quality: "other", bass,
    symbol: noteNames[root] + extension.suffix + (bass === null ? "" : `/${noteNames[bass]}`),
    pitches: extension.intervals.map(interval => (root + interval) % 12), reviewed: true };
  if (quality === "other") {
    if (root !== segment.root) throw new Error("请先选择可编辑的和弦性质");
    const base = segment.symbol?.split("/")[0];
    return { ...segment, bass, symbol: base ? base + (bass === null ? "" : `/${noteNames[bass]}`) : segment.symbol, reviewed: true };
  }
  if (!["maj", "min", "7", "maj7", "min7", "dim", "sus2", "sus4"].includes(quality)) throw new Error("和弦性质无效");
  return { ...segment, root, quality: quality as HarmonySegment["quality"], bass, pitches: [], symbol: null, reviewed: true };
}
function signature(chord: ChordCandidate | undefined) {
  if (!chord) return "gap";
  if (chord.quality === "N") return "N";
  return `${chord.root}:${chord.bass ?? chord.root}:${chordNotes(chord).map(note => note % 12).sort((a, b) => a - b).join(",")}:${chord.quality === "other" && !chord.pitches?.length ? chordLabel(chord) : ""}`;
}
export interface HarmonyDifference { start: number; end: number; model: string; kind: "label" | "boundary"; label: string }
export function harmonyDifferences(current: HarmonySegment[], others: [string, HarmonySegment[]][], duration: number): HarmonyDifference[] {
  return others.flatMap(([model, segments]) => {
    const bounds = [...new Set([0, duration, ...current.flatMap(s => [s.start, s.end]), ...segments.flatMap(s => [s.start, s.end])])].filter(t => t >= 0 && t <= duration).sort((a, b) => a - b);
    const result: HarmonyDifference[] = [];
    for (let i = 0; i < bounds.length - 1; i++) {
      const start = bounds[i], end = bounds[i + 1], mid = (start + end) / 2;
      const a = current[activeSegmentIndex(current, mid)], b = segments[activeSegmentIndex(segments, mid)];
      const labelDiff = signature(a) !== signature(b);
      const boundaryDiff = !!a && !!b && (Math.abs(a.start - b.start) > .05 || Math.abs(a.end - b.end) > .05);
      if (!labelDiff && !boundaryDiff) continue;
      const kind = labelDiff ? "label" : "boundary", label = b ? chordLabel(b) : "无分析覆盖";
      const previous = result.at(-1);
      if (previous?.end === start && previous.kind === kind && previous.label === label) previous.end = end;
      else result.push({ start, end, kind, model, label });
    }
    return result;
  }).sort((a, b) => a.start - b.start || a.end - b.end);
}
export function adoptChord(segments: HarmonySegment[], candidate: ChordCandidate, start: number, end: number): HarmonySegment[] {
  const outside = segments.flatMap(segment => {
    if (segment.end <= start || segment.start >= end) return [segment];
    return [
      ...(segment.start < start ? [{ ...segment, end: start }] : []),
      ...(segment.end > end ? [{ ...segment, start: end }] : []),
    ];
  });
  return [...outside, { ...candidate, start, end, reviewed: true }].sort((a, b) => a.start - b.start);
}

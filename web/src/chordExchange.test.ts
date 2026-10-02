import { expect, it } from "vitest";
import { chordPro, displayChord, exchangeChord, guitarShape, guitarShapes, guitarTuning } from "./chordExchange";
import { chordNotes, type SongHarmony } from "./musicTheory";
import { leadSheetBars } from "./leadSheet";
import { editChord } from "./harmonyEditing";

it("retains extensions, slash bass, N and original seconds across display transposition", () => {
  const first = editChord({ start: 0, end: 2.5, root: 0, quality: "maj", confidence: 1 }, 0, "maj9", 4);
  const analysis: SongHarmony = { version: 1, duration: 4, hop_seconds: .1, method: "test", warnings: [], key: null, chroma: [],
    segments: [first, { start: 2.5, end: 4, root: null, quality: "N", confidence: 0 }],
    structure: { version: 1, method: "test", melody_source: "unavailable", melody_coverage: 0, beats: [], bars: [
      { start: 0, end: 2.5, beats: 5, bpm: 120, complete: true, quarter_beats_per_bar: 5, key: null, pattern: [] },
      { start: 2.5, end: 4, beats: 3, bpm: 120, complete: true, quarter_beats_per_bar: 3, key: null, pattern: [] }] } };
  const before = JSON.stringify(analysis);
  const score = chordPro("中文练习", analysis, leadSheetBars(analysis, [{ start: 0, end: 1, tokens: [{ text: "中文歌词", ruby: "" }], reviewed: false }], 0, 4), 4, 2);
  expect(score).toContain("[Dmaj9/F#]");
  expect(score).toContain("[N.C.]");
  expect(score).toContain("{x_biliktv_segment: 0 2.5 Cmaj9/E}");
  expect(score).toContain("{time: 5/4}");
  expect(score).toContain("{time: 3/4}");
  expect(score).toContain("中文歌词");
  expect(chordNotes(displayChord(first, 2)).map(n => n % 12)).toEqual([6, 2, 6, 9, 1, 4]);
  expect(JSON.stringify(analysis)).toBe(before);
  expect(() => exchangeChord({ ...first, symbol: "C13(b9)/E" })).toThrow("不支持");
  expect(() => chordPro("{new_song}", analysis, [])).toThrow("保留符号");
});

it("validates every finite guitar shape against its chord pitch classes", () => {
  const rootNames: Record<string, number> = { C: 0, D: 2, E: 4, F: 5, G: 7, A: 9, B: 11 };
  for (const [name, shape] of Object.entries(guitarShapes)) {
    const quality = name.endsWith("m") ? "min" : name.endsWith("7") ? "7" : "maj";
    const chord = { root: rootNames[name[0]], quality, confidence: 1 } as const;
    const pitches = [...new Set(shape.flatMap((f, i) => f === null ? [] : [(guitarTuning[i] + f) % 12]))].sort((a, b) => a - b);
    expect(pitches).toEqual([...new Set(chordNotes(chord).map(n => n % 12))].sort((a, b) => a - b));
    expect(guitarShape(chord)).toEqual(shape);
    expect(guitarShape({ ...chord, bass: (chord.root + 4) % 12 })).toBeNull();
  }
});

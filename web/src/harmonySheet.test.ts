import { expect, it } from "vitest";
import {
  adoptChord,
  chordPro,
  displayChord,
  editChord,
  exchangeChord,
  guitarShape,
  guitarShapes,
  guitarTuning,
  harmonyDifferences,
  leadSheetBars,
  leadSheetPrint,
  leadSheetSvg,
} from "./features/studio/harmonySheet";
import { chordLabel, chordNotes, songHarmonyMidi, type HarmonySegment, type SongHarmony } from "./musicTheory";
import type { Cue } from "./types";

const chord: HarmonySegment = { start: 0, end: 4, root: 0, quality: "maj", confidence: 0.8, bass: 4 };

it("preserves slash bass through semantic edits and produces matching MIDI notes", () => {
  expect(chordLabel(chord)).toBe("C/E");
  expect(chordNotes(chord)).toEqual([40, 48, 52, 55]);
  const seventh = editChord(chord, 0, "7");
  expect(chordLabel(seventh)).toBe("C7/E");
  const ninth = editChord(seventh, 0, "9");
  expect(chordLabel(ninth)).toBe("C9/E");
  expect(chordNotes(ninth).map((n) => n % 12)).toEqual([4, 0, 4, 7, 10, 2]);
  expect(songHarmonyMidi([ninth], 4).length).toBeGreaterThan(30);
  expect(editChord(ninth, null, "N")).toMatchObject({ root: null, bass: null, pitches: [], symbol: null });
});

it("finds boundary differences, gaps and brief overlapping label disagreements", () => {
  const current = [
    { ...chord, bass: null, end: 2 },
    { ...chord, bass: null, start: 2, root: 7 },
  ];
  const other = [
    { ...current[0], end: 2.2 },
    { ...current[1], start: 2.2 },
  ];
  const diffs = harmonyDifferences(current, [["other", other]], 4);
  expect(diffs.some((d) => d.kind === "boundary")).toBe(true);
  expect(diffs.find((d) => d.kind === "label")).toMatchObject({ start: 2, end: 2.2 });
  const revised = adoptChord([chord], { ...chord, root: 7, bass: null }, 1, 2);
  expect(revised.map((s) => [s.start, s.end])).toEqual([
    [0, 1],
    [1, 2],
    [2, 4],
  ]);
  expect(revised[1].root).toBe(7);
  expect(adoptChord([], chord, 1, 2)).toEqual([{ ...chord, start: 1, end: 2, reviewed: true }]);
  expect(harmonyDifferences([chord], [["empty", []]], 4)[0].label).toBe("无分析覆盖");
});

it("retains extensions, slash bass, N and original seconds across display transposition", () => {
  const first = editChord({ start: 0, end: 2.5, root: 0, quality: "maj", confidence: 1 }, 0, "maj9", 4);
  const analysis: SongHarmony = {
    version: 1,
    duration: 4,
    hop_seconds: 0.1,
    method: "test",
    warnings: [],
    key: null,
    chroma: [],
    segments: [first, { start: 2.5, end: 4, root: null, quality: "N", confidence: 0 }],
    structure: {
      version: 1,
      method: "test",
      melody_source: "unavailable",
      melody_coverage: 0,
      beats: [],
      bars: [
        { start: 0, end: 2.5, beats: 5, bpm: 120, complete: true, quarter_beats_per_bar: 5, key: null, pattern: [] },
        { start: 2.5, end: 4, beats: 3, bpm: 120, complete: true, quarter_beats_per_bar: 3, key: null, pattern: [] },
      ],
    },
  };
  const before = JSON.stringify(analysis);
  const score = chordPro(
    "中文练习",
    analysis,
    leadSheetBars(analysis, [{ start: 0, end: 1, tokens: [{ text: "中文歌词", ruby: "" }], reviewed: false }], 0, 4),
    4,
    2,
  );
  expect(score).toContain("[Dmaj9/F#]");
  expect(score).toContain("[N.C.]");
  expect(score).toContain("{x_biliktv_segment: 0 2.5 Cmaj9/E}");
  expect(score).toContain("{time: 5/4}");
  expect(score).toContain("{time: 3/4}");
  expect(score).toContain("中文歌词");
  expect(chordNotes(displayChord(first, 2)).map((n) => n % 12)).toEqual([6, 2, 6, 9, 1, 4]);
  expect(JSON.stringify(analysis)).toBe(before);
  expect(() => exchangeChord({ ...first, symbol: "C13(b9)/E" })).toThrow("不支持");
  expect(() => chordPro("{new_song}", analysis, [])).toThrow("保留符号");
});

it("validates every finite guitar shape against its chord pitch classes", () => {
  const rootNames: Record<string, number> = { C: 0, D: 2, E: 4, F: 5, G: 7, A: 9, B: 11 };
  for (const [name, shape] of Object.entries(guitarShapes)) {
    const quality = name.endsWith("m") ? "min" : name.endsWith("7") ? "7" : "maj";
    const candidate = { root: rootNames[name[0]], quality, confidence: 1 } as const;
    const pitches = [...new Set(shape.flatMap((f, i) => (f === null ? [] : [(guitarTuning[i] + f) % 12])))].sort(
      (a, b) => a - b,
    );
    expect(pitches).toEqual([...new Set(chordNotes(candidate).map((n) => n % 12))].sort((a, b) => a - b));
    expect(guitarShape(candidate)).toEqual(shape);
    expect(guitarShape({ ...candidate, bass: (candidate.root + 4) % 12 })).toBeNull();
  }
});

it("places real-time chords and escaped lyrics into explicit measures", () => {
  const analysis = {
    duration: 4,
    segments: [
      { start: 0, end: 2, root: 0, quality: "maj", confidence: 1 },
      { start: 2, end: 4, root: 7, quality: "7", confidence: 1 },
    ],
  } as SongHarmony;
  const cues = [{ start: 0, end: 1, tokens: [{ text: "唱<&", ruby: "" }], reviewed: false }] as Cue[];
  const bars = leadSheetBars(analysis, cues, 120, 4);
  expect(bars.map((bar) => bar.chords)).toEqual([["C"], ["G7"]]);
  expect(bars[0].lyrics).toEqual(["唱<&"]);
  expect(leadSheetSvg(bars)).toContain("唱&lt;&amp;");
  expect(
    leadSheetBars(analysis, [{ ...cues[0], role: "male", singer_id: "male-1" }], 120, 4, 0, {
      "male-1": { display_name: "阿明" },
    })[0].lyrics,
  ).toEqual(["阿明：唱<&"]);
  expect(() => leadSheetBars(analysis, cues, 0, 4)).toThrow("BPM");
});

it("uses structured bars for variable meter and prints no-lyric measures", () => {
  const bars = [
    { start: 0, end: 2.5, beats: 5, bpm: 120, complete: true, quarter_beats_per_bar: 5, key: null, pattern: [] },
    { start: 2.5, end: 4, beats: 3, bpm: 120, complete: true, quarter_beats_per_bar: 3, key: null, pattern: [] },
  ];
  const analysis: SongHarmony = {
    version: 1,
    hop_seconds: 0.1,
    key: null,
    chroma: [],
    method: "test",
    warnings: [],
    duration: 4,
    segments: [{ start: 0, end: 4, root: null, quality: "N", confidence: 0 }],
    structure: {
      version: 1,
      melody_source: "unavailable",
      melody_coverage: 0,
      method: "test",
      bars,
      beats: [0, 0.5, 1, 1.5, 2, 2.5, 3, 3.5, 4],
    },
  };
  const result = leadSheetBars(analysis, [], 0, 4);
  expect(result.map((b) => b.meter)).toEqual(["5/4", "3/4"]);
  expect(result[0].chords).toEqual(["N"]);
  expect(leadSheetPrint(result)).toContain("@page");
  expect(leadSheetSvg(result)).toContain("模型结构");
  analysis.structure_correction = {
    version: 1,
    revision: 1,
    beats: [],
    meter_sections: [],
    local_keys: [],
    bars,
    confirmed: false,
  };
  expect(() => leadSheetBars(analysis, [], 120, 4)).toThrow("确认");
});

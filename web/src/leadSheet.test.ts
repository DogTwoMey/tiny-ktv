import { expect, it } from "vitest";
import { leadSheetBars, leadSheetSvg, leadSheetPrint } from "./leadSheet";
import type { SongHarmony } from "./musicTheory";
import type { Cue } from "./types";

it("places real-time chords and escaped lyrics into explicit measures", () => {
  const analysis = { duration: 4, segments: [
    { start: 0, end: 2, root: 0, quality: "maj", confidence: 1 },
    { start: 2, end: 4, root: 7, quality: "7", confidence: 1 },
  ] } as SongHarmony;
  const cues = [{ start: 0, end: 1, tokens: [{ text: "唱<&", ruby: "" }], reviewed: false }] as Cue[];
  const bars = leadSheetBars(analysis, cues, 120, 4);
  expect(bars.map(bar => bar.chords)).toEqual([["C"], ["G7"]]);
  expect(bars[0].lyrics).toEqual(["唱<&"]);
  expect(leadSheetSvg(bars)).toContain("唱&lt;&amp;");
  expect(leadSheetBars(analysis, [{ ...cues[0], role: "male", singer_id: "male-1" }], 120, 4, 0,
    { "male-1": { display_name: "阿明" } })[0].lyrics).toEqual(["阿明：唱<&"]);
  expect(() => leadSheetBars(analysis, cues, 0, 4)).toThrow("BPM");
});

it("uses structured bars for variable meter and prints no-lyric measures", () => {
  const bars = [{ start: 0, end: 2.5, beats: 5, bpm: 120, complete: true, quarter_beats_per_bar: 5, key: null, pattern: [] },
    { start: 2.5, end: 4, beats: 3, bpm: 120, complete: true, quarter_beats_per_bar: 3, key: null, pattern: [] }];
  const analysis: SongHarmony = { version: 1, hop_seconds: .1, key: null, chroma: [], method: "test", warnings: [], duration: 4,
    segments: [{ start: 0, end: 4, root: null, quality: "N", confidence: 0 }],
    structure: { version: 1, melody_source: "unavailable", melody_coverage: 0, method: "test", bars, beats: [0, .5, 1, 1.5, 2, 2.5, 3, 3.5, 4] } };
  const result = leadSheetBars(analysis, [], 0, 4);
  expect(result.map(b => b.meter)).toEqual(["5/4", "3/4"]);
  expect(result[0].chords).toEqual(["N"]);
  expect(leadSheetPrint(result)).toContain("@page");
  expect(leadSheetSvg(result)).toContain("模型结构");
  analysis.structure_correction = { version: 1, revision: 1, beats: [], meter_sections: [], local_keys: [], bars, confirmed: false };
  expect(() => leadSheetBars(analysis, [], 120, 4)).toThrow("确认");
});

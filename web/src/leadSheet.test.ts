import { expect, it } from "vitest";
import { leadSheetBars, leadSheetSvg } from "./leadSheet";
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

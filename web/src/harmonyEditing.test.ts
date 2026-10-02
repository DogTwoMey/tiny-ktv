import { expect, it } from "vitest";
import { adoptChord, editChord, harmonyDifferences } from "./harmonyEditing";
import { chordLabel, chordNotes, songHarmonyMidi, type HarmonySegment } from "./musicTheory";

const chord: HarmonySegment = { start: 0, end: 4, root: 0, quality: "maj", confidence: .8, bass: 4 };
it("preserves slash bass through semantic edits and produces matching MIDI notes", () => {
  expect(chordLabel(chord)).toBe("C/E");
  expect(chordNotes(chord)).toEqual([40, 48, 52, 55]);
  const seventh = editChord(chord, 0, "7");
  expect(chordLabel(seventh)).toBe("C7/E");
  const ninth = editChord(seventh, 0, "9");
  expect(chordLabel(ninth)).toBe("C9/E");
  expect(chordNotes(ninth).map(n => n % 12)).toEqual([4, 0, 4, 7, 10, 2]);
  expect(songHarmonyMidi([ninth], 4).length).toBeGreaterThan(30);
  expect(editChord(ninth, null, "N")).toMatchObject({ root: null, bass: null, pitches: [], symbol: null });
});
it("finds boundary differences, gaps and brief overlapping label disagreements", () => {
  const current = [{ ...chord, bass: null, end: 2 }, { ...chord, bass: null, start: 2, root: 7 }];
  const other = [{ ...current[0], end: 2.2 }, { ...current[1], start: 2.2 }];
  const diffs = harmonyDifferences(current, [["other", other]], 4);
  expect(diffs.some(d => d.kind === "boundary")).toBe(true);
  expect(diffs.find(d => d.kind === "label")).toMatchObject({ start: 2, end: 2.2 });
  const revised = adoptChord([chord], { ...chord, root: 7, bass: null }, 1, 2);
  expect(revised.map(s => [s.start, s.end])).toEqual([[0, 1], [1, 2], [2, 4]]);
  expect(revised[1].root).toBe(7);
  expect(adoptChord([], chord, 1, 2)).toEqual([{ ...chord, start: 1, end: 2, reviewed: true }]);
  expect(harmonyDifferences([chord], [["empty", []]], 4)[0].label).toBe("无分析覆盖");
});

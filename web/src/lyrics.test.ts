import { describe, expect, it } from "vitest";
import {
  activeCue,
  editCue,
  parseLrc,
  parseNotation,
  progress,
  timedTokens,
} from "./lyrics";
import type { Cue } from "./types";

const cue: Cue = {
  start: 1,
  end: 3,
  tokens: [{ text: "你好", ruby: "" }],
  words: [
    { text: "你", start: 1, end: 1.6 },
    { text: "好", start: 2, end: 2.8 },
  ],
  reviewed: true,
};
describe("lyric playback and edits", () => {
  it("keeps silence gaps and end boundaries outside a cue", () => {
    expect(activeCue([cue], 0.9)).toBe(-1);
    expect(activeCue([cue], 1)).toBe(0);
    expect(activeCue([cue], 3)).toBe(-1);
    expect(progress(2, 2.8, 1.8)).toBe(0);
    expect(progress(2, 2.8, 3)).toBe(1);
  });
  it("invalidates word timing on text/timing changes but preserves it for ruby edits", () => {
    expect(editCue(cue, "您好", 1, 3).words).toBeUndefined();
    expect(editCue(cue, "你好", 1.1, 3).words).toBeUndefined();
    expect(editCue(cue, "{你|ni}好", 1, 3).words).toEqual(cue.words);
    expect(editCue(cue, "你好", 1, 3).reviewed).toBe(false);
  });
  it("parses ruby and rejects broken notation without losing input", () => {
    expect(parseNotation("{世界|せかい}へ")).toEqual([
      { text: "世界", ruby: "せかい" },
      { text: "へ", ruby: "" },
    ]);
    expect(() => parseNotation("{broken")).toThrow();
    expect(() => parseNotation("a\nb")).toThrow();
  });
  it("keeps ruby groups aligned when a model word crosses a token boundary", () => {
    const result = timedTokens(
      {
        ...cue,
        tokens: [
          { text: "你", ruby: "ni" },
          { text: "好", ruby: "" },
        ],
        words: [{ text: "你好", start: 1, end: 3 }],
      },
      2,
    );
    expect(result[0].ruby).toBe("ni");
    expect(result[0].pieces).toEqual([{ text: "你", fill: 1 }]);
    expect(result[1].pieces).toEqual([{ text: "好", fill: 0 }]);
  });
  it("imports repeated LRC tags and rejects ambiguous or out-of-range timing", () => {
    const cues = parseLrc("[00:01.00][00:03.00]你好\n[00:04.00]世界", 6);
    expect(cues.map((row) => [row.start, row.end])).toEqual([
      [1, 3],
      [3, 4],
      [4, 6],
    ]);
    expect(cues.every((row) => !row.reviewed && !row.words)).toBe(true);
    expect(() => parseLrc("[00:01]a\n[00:01]b", 6)).toThrow();
    expect(() => parseLrc("[00:08]a", 6)).toThrow();
  });
});

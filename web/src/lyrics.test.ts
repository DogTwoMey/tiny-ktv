import { describe, expect, it } from "vitest";
import {
  activeCue,
  editCue,
  parseLrc,
  parseNotation,
  progress,
  timedTokens,
  activeCues,
  shiftCues,
  validateCues,
  replaceCue,
  singerTimelineColor,
  timingWarning,
  alignmentHighlight,
  alignedReferenceCues,
  lyricCoverage,
  lyricHighlightColor,
} from "./lyrics";
import type { Cue, Project } from "./types";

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
  it("exposes only aligned lines from a lyric reference", () => {
    const aligned = { ...cue, alignment: { uncertain: false, probability: .95 } };
    const estimated = { ...cue, start: 3, end: 5, alignment: { uncertain: true, probability: .2, estimated: true } };
    const project: Project = { version: 1, title: "Lyrics", language: "zh", video: "song.mp4", audio: "song.wav",
      duration: 5, key: 0, reference: { text: "你好", status: "lyrics_found" }, cues: [aligned, estimated] };
    expect(alignedReferenceCues(project)).toEqual([aligned]);
    expect(alignedReferenceCues({ ...project, reference: undefined })).toEqual([]);
  });
  it("keeps complete lyrics while marking the time covered by a chord", () => {
    const line = { ...cue, start: 0, end: 4, tokens: [{ text: "ABCDEFGH", ruby: "" }], words: undefined };
    expect(lyricCoverage(line, 1, 2)).toEqual([
      { text: "AB", covered: false }, { text: "CD", covered: true }, { text: "EFGH", covered: false },
    ]);
    expect(lyricCoverage(cue, 1.7, 2.1)).toEqual([
      { text: "你", covered: false }, { text: "好", covered: true },
    ]);
    expect(lyricCoverage(line, 4, 5)).toEqual([{ text: "ABCDEFGH", covered: false }]);
  });
  it("uses the subtitle highlight color for each singer", () => {
    const project: Project = { version: 1, title: "Colors", language: "zh", video: "song.mp4", audio: "song.wav",
      duration: 5, key: 0, cues: [], subtitle_style: { mode: "karaoke", font_size: 48, color: "#123456", bottom: 110,
        next_line: true, countdown: false }, singers: { "female-1": { display_name: "女声 1", color: "#654321" } } };
    expect(lyricHighlightColor(cue, project)).toBe("#123456");
    expect(lyricHighlightColor({ ...cue, role: "female", singer_id: "female-1" }, project)).toBe("#654321");
  });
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
  it("retains simultaneous male and female lyrics and rejects collisions in a singer lane", () => {
    const cues: Cue[] = [{ ...cue, role: "male" }, { ...cue, role: "female", start: 1.2, words: undefined }];
    validateCues(cues, 8);
    expect(activeCues(cues, 2).map(item => item.role)).toEqual(["male", "female"]);
    expect(() => validateCues([cues[0], { ...cues[1], role: "male" }], 8)).toThrow("重叠");
    expect(() => validateCues([cues[0], { ...cues[1], role: "duet" }], 8)).toThrow("重叠");
  });
  it("moves lyrics and acoustic words together and rejects invalid offsets atomically", () => {
    const project: Project = { version: 1, title: "Timing", language: "zh", video: "video.mp4", audio: "audio.wav", duration: 8, key: 0, cues: [cue] };
    const shifted = shiftCues(project, [0], .25);
    expect(shifted.cues[0].words?.map(word => word.start)).toEqual([1.25, 2.25]);
    expect(shifted.cues[0].reviewed).toBe(false);
    expect(project.cues[0]).toBe(cue);
    expect(() => shiftCues(project, [0], -2)).toThrow();
    expect(() => validateCues([{ ...cue, words: [{ text: "你好", start: 1, end: 4 }] }], 8)).toThrow("逐词");
  });
  it("keeps the edited singer selected when its start crosses another singer", () => {
    const male: Cue = { ...cue, role: "male", words: undefined };
    const female: Cue = { ...cue, role: "female", start: 1.5, words: undefined };
    const project: Project = { version: 1, title: "Duet", language: "zh", video: "v.mp4", audio: "a.wav", duration: 8, key: 0, cues: [male, female] };
    const updated = { ...male, start: 2, end: 4, tokens: [{ text: "新词", ruby: "" }] };
    const result = replaceCue(project, 0, updated);
    expect(result.index).toBe(1);
    expect(result.value.cues[0]).toBe(female);
    expect(result.value.cues[1]).toBe(updated);
    expect(project.cues).toEqual([male, female]);
  });
  it("colors each identified singer consistently across timeline and lyric rows", () => {
    const male = { ...cue, role: "male" as const, singer_id: "male-1" };
    expect(singerTimelineColor(male)).toBe(singerTimelineColor({ ...male, start: 5 }));
    expect(singerTimelineColor(male)).not.toBe(singerTimelineColor({ ...male, singer_id: "male-2" }));
    expect(singerTimelineColor(male)).not.toBe(singerTimelineColor({ ...male, role: "female", singer_id: "female-1" }));
    expect(singerTimelineColor(male, { singers: { "male-1": { display_name: "甲", color: "#123456" } } })).toBe("#123456");
    expect(singerTimelineColor({ ...male, singer_id: "male-2" }, { role_colors: { male: "#654321" } })).toBe("#654321");
  });
  it("distinguishes provisional line timing from missing character alignment", () => {
    expect(timingWarning({ ...cue, alignment: { estimated: true } })).toBe("时间待打点");
    expect(timingWarning({ ...cue, words: undefined, alignment: { word_detail: "unavailable" } })).toBe("逐字待校");
    expect(alignmentHighlight({ ...cue, alignment: { estimated: true, uncertain: true } })).toBe("unmatched");
    expect(alignmentHighlight({ ...cue, alignment: { uncertain: true } })).toBe("uncertain");
    expect(alignmentHighlight(cue)).toBe("");
  });
});

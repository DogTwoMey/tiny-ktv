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
  retuneCue,
  singerTimelineColor,
  timingWarning,
  alignmentHighlight,
  canFillWordTiming,
  sameTimingLine,
  sameTimingTarget,
  confirmCue,
  cueNeedsReview,
  alignedReferenceCues,
  lyricCoverage,
  lyricHighlightColor,
  lyricCharacters,
  wordsFromTimingBlocks,
  adjustTimingBlock,
  reflowCues,
  cueText,
  formatCueRange,
} from "./lyrics";
import type { Cue, Project } from "./types";
import { nextReviewIndex } from "./workspace";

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
  it("only fills missing timing for the same confirmed line and voice", () => {
    const line = { ...cue, reviewed: false, words: undefined, alignment: { estimated: true } };
    const target = confirmCue(line);
    expect(canFillWordTiming(target)).toBe(true);
    expect(sameTimingTarget({ ...target }, target)).toBe(true);
    for (const changed of [undefined, { ...target, start: 0 }, { ...target, end: 4 },
      { ...target, singer_id: "other" }, editCue(target, "早安", 1, 3)]) {
      if (changed) expect(sameTimingLine(changed, target)).toBe(false);
      expect(sameTimingTarget(changed, target)).toBeFalsy();
    }
    expect(sameTimingTarget({ ...target, role: "female" }, target)).toBe(false);
    expect(canFillWordTiming(line)).toBe(false);
    expect(canFillWordTiming(cue)).toBe(false);
    expect(canFillWordTiming({ ...target, timing_blocks: cue.words })).toBe(false);
    expect(canFillWordTiming({ ...target, word_timing_source: "manual" })).toBe(false);
  });

  it("accepts refined ruby from timing but protects edits made while waiting", () => {
    const target = { ...cue, words: undefined, tokens: parseNotation("{送っ|おくっ}て") };
    const timed = { ...target, tokens: parseNotation("{送|おく}って") };
    expect(sameTimingLine(timed, target)).toBe(true);
    expect(sameTimingTarget(timed, target)).toBe(false);
    expect(sameTimingLine({ ...timed, role: "female" }, target)).toBe(false);
  });

  it("reflows existing lyrics without losing acoustic gaps, ruby, roles or text", () => {
    const row: Cue = { start: .5, end: 4, tokens: [{ text: "你", ruby: "nǐ" }, { text: "好世界", ruby: "" }],
      words: [{ text: "你好", start: 1, end: 2 }, { text: "世界", start: 2.5, end: 3.5 }],
      timing_blocks: [{ text: "你好世界", start: .5, end: 4 }], role: "female", singer_id: "female-2", reviewed: true };
    const project: Project = { version: 1, title: "Reflow", language: "zh", video: "v", audio: "a", duration: 8,
      key: 0, cues: [row], reference: { text: "你好世界", reviewed: true } };
    const split = reflowCues(project, "{你|nǐ}好\n世界");
    expect(split.cues.map(cue => [cueText(cue), cue.start, cue.end])).toEqual([["你好", .5, 2], ["世界", 2.5, 4]]);
    expect(split.cues.flatMap(cue => cue.words || [])).toEqual(row.words);
    expect(split.cues.flatMap(cue => cue.timing_blocks || [])).toEqual([
      { text: "你好", start: .5, end: 2 }, { text: "世界", start: 2.5, end: 4 }]);
    expect(split.cues.every(cue => cue.role === "female" && cue.singer_id === "female-2" && !cue.reviewed)).toBe(true);
    expect(split.cues[0].tokens[0].ruby).toBe("nǐ");
    expect(split.reference).toBe(project.reference);
    expect(reflowCues(split, "{你|nǐ}好世界").cues[0].words).toEqual(row.words);
    const insideGroup = reflowCues(project, "{你|nǐ}\n好 世界");
    expect(insideGroup.cues[1].words).toEqual([{ text: "好 ", start: 1.5, end: 2 }, { text: "世界", start: 2.5, end: 3.5 }]);
    expect(reflowCues(project, "{你|nǐ}好世界").cues[0]).toBe(row);
    const provisional = reflowCues({ ...project, cues: [{ ...row, words: undefined, timing_blocks: undefined }] }, "你好\n世界");
    expect(provisional.cues.map(cue => [cue.start, cue.end])).toEqual([[.5, 2.25], [2.25, 4]]);
    expect(provisional.cues.every(cue => cue.alignment?.estimated)).toBe(true);
    const unicode = { ...row, tokens: [{ text: "𠮷你好", ruby: "" }], timing_blocks: undefined,
      words: [{ text: "𠮷你好", start: 1, end: 4 }] };
    expect(reflowCues({ ...project, cues: [unicode] }, "𠮷\n你好").cues[0].words).toEqual([{ text: "𠮷", start: 1, end: 2 }]);
    expect(() => reflowCues(project, "你好世")).toThrow("原有歌词");
    expect(() => reflowCues({ ...split, cues: [split.cues[0], { ...split.cues[1], singer_id: "female-1" }] }, "你好世界"))
      .toThrow("演唱者");
    expect(project.cues[0]).toBe(row);
    expect(row.words![0].end).toBe(2);
  });
  it("creates uniform character times within each colored block while retaining punctuation", () => {
    const blocks = [{ text: "“只说 ", start: 1, end: 2 }, { text: "给你呢。”", start: 2.5, end: 5.5 }];
    expect(lyricCharacters("“只说 给你呢。”")).toEqual(["“只", "说 ", "给", "你", "呢。”"]);
    const words = wordsFromTimingBlocks("“只说 给你呢。”", 1, 6, blocks);
    expect(words).toEqual([{ text: "“只", start: 1, end: 1.5 }, { text: "说 ", start: 1.5, end: 2 },
      { text: "给", start: 2.5, end: 3.5 }, { text: "你", start: 3.5, end: 4.5 }, { text: "呢。”", start: 4.5, end: 5.5 }]);
    expect(() => wordsFromTimingBlocks("只说给你呢", 1, 6, blocks)).toThrow("一致");
    expect(() => wordsFromTimingBlocks("你好", 1, 6, [{ text: "你好", start: 1, end: 1.001 }])).toThrow("逐词");
  });
  it("resizes block edges independently while retaining gaps and neighboring times", () => {
    const blocks = [{ text: "只说", start: 1, end: 2 }, { text: "给你", start: 2, end: 3 }, { text: "呢", start: 3, end: 4 }];
    const trimmedStart = adjustTimingBlock(blocks, 1, 2.25, 3, 1, 4, "start");
    const trimmedBoth = adjustTimingBlock(trimmedStart, 1, 2.25, 2.75, 1, 4, "end");
    expect(trimmedBoth.map(block => [block.start, block.end])).toEqual([[1, 2], [2.25, 2.75], [3, 4]]);
    expect(trimmedBoth[0]).toBe(blocks[0]);
    expect(trimmedBoth[2]).toBe(blocks[2]);
    expect(wordsFromTimingBlocks("只说给你呢", 1, 4, trimmedBoth)).toHaveLength(5);
    expect(blocks[0].end).toBe(2);
  });
  it("clamps every edge at neighbors, cue bounds and the minimum character duration", () => {
    const blocks = [{ text: "只说", start: 1.2, end: 2 }, { text: "给你", start: 2.2, end: 2.8 }, { text: "呢", start: 3, end: 3.8 }];
    expect(adjustTimingBlock(blocks, 1, 0, 2.8, 1, 4, "start")[1]).toEqual({ ...blocks[1], start: 2 });
    expect(adjustTimingBlock(blocks, 1, 2.2, 9, 1, 4, "end")[1]).toEqual({ ...blocks[1], end: 3 });
    expect(adjustTimingBlock(blocks, 0, -1, 2, 1, 4, "start")[0].start).toBe(1);
    expect(adjustTimingBlock(blocks, 2, 3, 9, 1, 4, "end")[2].end).toBe(4);
    expect(adjustTimingBlock(blocks, 1, 9, 2.8, 1, 4, "start")[1].start).toBeCloseTo(2.79);
    expect(adjustTimingBlock(blocks, 1, 2.2, 0, 1, 4, "end")[1].end).toBeCloseTo(2.21);
    const precise = [{ text: "只", start: 1, end: 2.0004 }, { text: "说", start: 2.2, end: 2.8 }, { text: "呢", start: 3.0006, end: 4 }];
    expect(adjustTimingBlock(precise, 1, 0, 2.8, 1, 4, "start")[1].start).toBe(2.0004);
    expect(adjustTimingBlock(precise, 1, 2.2, 9, 1, 4, "end")[1].end).toBe(3.0006);
    const short = [{ text: "呢", start: 1.1, end: 1.11 }];
    expect(wordsFromTimingBlocks("呢", 1.1, 1.11, adjustTimingBlock(short, 0, 0, 1.11, 1.1, 1.11, "start"))).toHaveLength(1);
    expect(() => adjustTimingBlock(blocks, 1, NaN, 2.8, 1, 4, "start")).toThrow("有效秒数");
  });
  it("preserves block grouping when shifting time and clears it after lyric edits", () => {
    const row = { ...cue, timing_blocks: [{ text: "你好", start: 1, end: 3 }] };
    const project: Project = { version: 1, title: "Blocks", language: "zh", video: "v", audio: "a", duration: 8, key: 0, cues: [row] };
    expect(shiftCues(project, [0], .25).cues[0].timing_blocks).toEqual([{ text: "你好", start: 1.25, end: 3.25 }]);
    expect(editCue(row, "您好", 1, 3).timing_blocks).toBeUndefined();
    expect(editCue(row, "{你|ni}好", 1, 3).timing_blocks).toEqual(row.timing_blocks);
  });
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
  it("starts a ruby glyph on its own beat when the preceding token owns the space", () => {
    const line = {
      ...cue,
      tokens: parseNotation("あ {肩|かた}"),
      words: [{ text: "あ", start: 0, end: 1 }, { text: " 肩", start: 1, end: 2 }],
    };
    const [left, right] = timedTokens(line, 1.25);
    expect(left.pieces.map((p) => p.text).join("")).toBe("あ ");
    expect(right.pieces).toEqual([{ text: "肩", fill: .25 }]);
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
  it("keeps repeated word LRC offsets, ruby, and silent gaps through playback", () => {
    const [first, middle, last] = parseLrc(
      "[offset:+125]\n[00:01][00:05]<00:01.2>{明日|あす}<00:01.555><00:01.9>へ<00:02>\n[00:03]雲", 10,
    );
    expect(first).toMatchObject({
      start: 1.125, end: 2.125, tokens: parseNotation("{明日|あす}へ"), word_timing_source: "synced_lrc",
      words: [{ text: "明日", start: 1.325, end: 1.68 }, { text: "へ", start: 2.025, end: 2.125 }],
    });
    expect(middle.words).toBeUndefined();
    expect(last.words).toEqual([{ text: "明日", start: 5.325, end: 5.68 }, { text: "へ", start: 6.025, end: 6.125 }]);
    expect(timedTokens(first, 1.8).map(t => t.pieces[0].fill)).toEqual([1, 0]);
  });
  it("ends the last word on an explicit LRC clear marker without adding empty rows", () => {
    const rows = parseLrc("[offset:-50]\n[00:00]\n[00:01]青<00:01.4>草\n[00:02]\n[00:06]\n[00:06]袅袅\n[00:07]", 10);
    expect(rows.map(row => row.end)).toEqual([1.95, 6.95]);
    expect(rows[0].words?.at(-1)?.end).toBe(1.95);
    expect(() => parseLrc("[00:01]\n[00:02]", 10)).toThrow();
  });
  it("checks enhanced LRC intervals and counts visible characters after tag expansion", () => {
    const [first] = parseLrc("[00:01]one <00:01.45> two<00:02> <00:02.3>three\n[00:03]four", 4);
    expect(cueText(first)).toBe("one  two three");
    expect(first.words?.at(-1)).toEqual({ text: "three", start: 2.3, end: 3 });
    for (const line of ["<00:00.9>春", "春<00:03.1>", "春<00:01.5>风<00:01.4>", "春<00:01>风", "<00:61>春", "<00:01.2345>春"])
      expect(() => parseLrc("[00:01]" + line + "\n[00:03]晴", 4)).toThrow();
    const repeats = Array.from({ length: 21 }, (_, i) => "[00:" + i + "]").join("");
    expect(() => parseLrc(repeats + "春".repeat(500), 25)).toThrow();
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
  it("clears uncertain, estimated, and unavailable alignment warnings when confirming a cue", () => {
    // Reproduces a cue that already had reviewed=true while retaining uncertain=true ("对齐待试听").
    const staleUncertain: Cue = {
      ...cue,
      reviewed: true,
      alignment: { uncertain: true, probability: 0.28 },
    };
    expect(cueNeedsReview(staleUncertain)).toBe(true);
    expect(timingWarning(staleUncertain)).toBe("对齐待试听");
    expect(alignmentHighlight(staleUncertain)).toBe("uncertain");
    expect(nextReviewIndex([cue, staleUncertain], 0, cueNeedsReview)).toBe(1);

    const confirmedUncertain = confirmCue(staleUncertain);
    expect(cueNeedsReview(confirmedUncertain)).toBe(false);
    expect(confirmedUncertain.reviewed).toBe(true);
    expect(confirmedUncertain.alignment).toEqual({ uncertain: false, probability: 0.28 });
    expect(timingWarning(confirmedUncertain)).toBe("");
    expect(alignmentHighlight(confirmedUncertain)).toBe("");

    const provisional: Cue = {
      ...cue,
      words: undefined,
      reviewed: false,
      alignment: { estimated: true, uncertain: true, probability: 0 },
    };
    const confirmedEstimated = confirmCue(provisional);
    expect(cueNeedsReview(confirmedEstimated)).toBe(false);
    expect(confirmedEstimated.alignment).toBeUndefined();
    expect(alignmentHighlight(confirmedEstimated)).toBe("");
    expect(timingWarning(confirmedEstimated)).toBe("行级时间");

    const wordUnavailable: Cue = {
      ...cue,
      words: undefined,
      reviewed: false,
      alignment: { uncertain: false, probability: 0.8, word_detail: "unavailable" },
    };
    const confirmedWordUnavailable = confirmCue(wordUnavailable);
    expect(cueNeedsReview(confirmedWordUnavailable)).toBe(false);
    expect(timingWarning(confirmedWordUnavailable)).toBe("行级时间");
  });
  it("retunes single cue boundaries and nudges while trimming touching same-role neighbors", () => {
    const c1: Cue = { start: 10, end: 14, tokens: [{ text: "第一句", ruby: "" }], words: [{ text: "第一句", start: 10.2, end: 13.4 }], reviewed: true, role: "female" };
    const c2: Cue = { start: 14, end: 16, tokens: [{ text: "第二句", ruby: "" }], words: [{ text: "第二句", start: 14.2, end: 15.6 }], reviewed: false, role: "female" };
    const c3: Cue = { start: 16, end: 19, tokens: [{ text: "第三句", ruby: "" }], reviewed: false, role: "female" };
    const project: Project = { version: 1, title: "Retune", language: "zh", video: "v", audio: "a", duration: 24, key: 0, cues: [c1, c2, c3] };

    const markedStart = retuneCue(project, 1, { start: 13.6 });
    expect(markedStart.value.cues[0].end).toBe(13.6);
    expect(markedStart.value.cues[0].words).toEqual(c1.words);
    expect(markedStart.value.cues[1].start).toBe(13.6);
    expect(markedStart.value.cues[1].reviewed).toBe(true);

    const markedEnd = retuneCue(markedStart.value, 1, { end: 16.4 });
    expect(markedEnd.value.cues[1].end).toBe(16.4);
    expect(markedEnd.value.cues[2].start).toBe(16.4);

    const nudged = retuneCue(project, 1, { shift: -0.1 });
    expect(nudged.value.cues[0].end).toBe(13.9);
    expect(nudged.value.cues[1].start).toBe(13.9);
    expect(nudged.value.cues[1].end).toBe(15.9);
    expect(nudged.value.cues[1].words).toEqual([{ text: "第二句", start: 14.1, end: 15.5 }]);
  });
  it("formats sub-second cue ranges with tenths and shows calm harmony status instead of red errors", () => {
    expect(formatCueRange(24.72, 24.96)).toBe("0:24.7 — 0:25.0");
    expect(formatCueRange(20.46, 24.72)).toBe("0:20 — 0:24");
    const harmony: Cue = {
      start: 24.72,
      end: 24.96,
      tokens: [{ text: "(Bora sana, Bora sana)", ruby: "" }],
      reviewed: false,
      alignment: { uncertain: true, estimated: true, probability: 0 },
    };
    expect(timingWarning(harmony)).toBe("和声时间待确认");
    expect(alignmentHighlight(harmony)).toBe("");
  });
  it("keeps harmony cues on an independent timing lane without shrinking overlapping regular lyrics", () => {
    const regular1: Cue = { start: 20.46, end: 24.72, role: "female", tokens: [{ text: "进土壤 长成了愿望和新故乡", ruby: "" }], reviewed: true };
    const harmony: Cue = { start: 22.72, end: 24.92, tokens: [{ text: "(Bora sana, Bora sana)", ruby: "" }], reviewed: false };
    const regular2: Cue = { start: 24.96, end: 26.56, role: "female", tokens: [{ text: "我的朋友", ruby: "" }], reviewed: true };
    validateCues([regular1, harmony, regular2], 30);
    expect(() =>
      validateCues([regular1, harmony, { start: 24.1, end: 24.95, tokens: [{ text: "(Echo)", ruby: "" }], reviewed: false }, regular2], 30),
    ).toThrow("重叠");

    const project: Project = {
      version: 1, title: "HarmonyLane", language: "zh", video: "v", audio: "a", duration: 30, key: 0,
      cues: [regular1, harmony, regular2],
    };
    const retuned = retuneCue(project, 1, { start: 22.3, end: 25.1 });
    expect([retuned.value.cues[0].start, retuned.value.cues[0].end]).toEqual([20.46, 24.72]);
    expect([retuned.value.cues[1].start, retuned.value.cues[1].end]).toEqual([22.3, 25.1]);
    expect([retuned.value.cues[2].start, retuned.value.cues[2].end]).toEqual([24.96, 26.56]);
    expect(singerTimelineColor(harmony, project)).toBe("#B39DDB");
    expect(lyricHighlightColor(harmony, project)).toBe("#DFD2FF");
  });
});

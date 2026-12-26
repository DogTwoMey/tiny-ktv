import { expect, it } from "vitest";
import {
  assignCueRole, cuesInBox, lyricTimelineRows, mergeSinger, nextSinger, singleSingerProject, timelineFollowScrollLeft, timelineScrollLeft, timelineTickStep,
} from "./features/studio/timelineView";
import { singerTracksForProject } from "./trackAudio";
import { DEFAULT_MIX_SETTINGS, type Project } from "./types";

it("uses finer time marks when the lyric track is enlarged", () => {
  expect(timelineTickStep(240, 1)).toBe(30);
  expect(timelineTickStep(240, 16)).toBe(2);
});

it("centers the playhead while clamping at both ends", () => {
  expect(timelineScrollLeft(240, 0, 400, 1600)).toBe(0);
  expect(timelineScrollLeft(240, 120, 400, 1600)).toBe(600);
  expect(timelineScrollLeft(240, 240, 400, 1600)).toBe(1200);
  expect(timelineScrollLeft(240, 120, 400, 400)).toBe(0);
});

it("moves the timeline window when playback crosses its visible margin", () => {
  expect(timelineFollowScrollLeft(240, 60, 400, 1600, 100)).toBe(100);
  expect(timelineFollowScrollLeft(240, 90, 400, 1600, 100)).toBe(300);
  expect(timelineFollowScrollLeft(240, 150, 400, 1600, 700)).toBe(700);
  expect(timelineFollowScrollLeft(240, 50, 400, 1600, 700)).toBeCloseTo(233.333, 2);
  expect(timelineFollowScrollLeft(240, 240, 400, 1600, 700)).toBe(1200);
  expect(timelineFollowScrollLeft(240, 120, 400, 400, 0)).toBe(0);
});

it("returns a split song to one lead without changing timing, harmony or the undo snapshot", () => {
  const project: Project = {
    version: 1, title: "Solo", language: "zh", video: "v", audio: "a", duration: 5, key: 0, singer_mode: "voices",
    singers: { "male-1": { display_name: "甲" } }, singer_analysis: { mode: "gender" },
    mix_settings: { ...DEFAULT_MIX_SETTINGS, tempo: 0.9, singer_gains: { "male-1": 0 }, singer_solo: ["male-1"] },
    cues: [
      { start: 0, end: 2, tokens: [{ text: "春", ruby: "chūn" }], words: [{ text: "春", start: 0, end: 1 }],
        role: "male", role_source: "auto", singer_id: "male-1", singer_score: 0.84, role_score: 0.91, reviewed: true },
      { start: 1, end: 2, tokens: [{ text: "（啊）", ruby: "" }], role: "female", role_source: "manual", reviewed: false },
      { start: 2, end: 3, tokens: [{ text: "风", ruby: "" }], role: "duet", reviewed: true },
    ],
  };
  const solo = singleSingerProject(project);
  expect(solo.singer_mode).toBe("off");
  expect(solo.singers).toEqual({});
  expect(solo.singer_analysis).toBeUndefined();
  expect(solo.cues[0]).toEqual({ start: 0, end: 2, tokens: project.cues[0].tokens, words: project.cues[0].words, reviewed: true });
  expect(lyricTimelineRows(solo, []).map(row => row.id)).toEqual(["lead", "harmony"]);
  expect(solo.mix_settings).toEqual({ ...DEFAULT_MIX_SETTINGS, tempo: 0.9, singer_gains: {}, singer_solo: [] });
  expect(project.cues[0].singer_id).toBe("male-1");
  expect(project.mix_settings?.singer_solo).toEqual(["male-1"]);
  const overlap = { ...project.cues[1], tokens: [{ text: "夏", ruby: "" }] };
  expect(() => singleSingerProject({ ...project, cues: [project.cues[0], overlap] })).toThrow("第 2 句");
});

it("keeps a gender overview collapsed and reveals its singer rows on demand", () => {
  const project: Pick<Project, "cues" | "singers"> = { cues: [
    { role: "female", singer_id: "female-1", start: 0, end: 1, tokens: [{ text: "一", ruby: "" }], reviewed: false },
    { role: "female", singer_id: "female-2", start: 1, end: 2, tokens: [{ text: "二", ruby: "" }], reviewed: false },
    { role: "female", start: 2, end: 3, tokens: [{ text: "三", ruby: "" }], reviewed: false },
    { role: "male", singer_id: "male-1", start: 3, end: 4, tokens: [{ text: "四", ruby: "" }], reviewed: false },
  ], singers: { "female-1": { display_name: "洛天依" }, "female-2": { display_name: "乐正绫" } } };
  const collapsed = lyricTimelineRows(project, []);
  expect(collapsed.map(row => row.id)).toEqual(["male", "female"]);
  expect(collapsed[1].cueIndices).toEqual([0, 1, 2]);
  expect(collapsed[1].childCount).toBe(3);
  const expanded = lyricTimelineRows(project, ["female"]);
  expect(expanded.map(row => row.id)).toEqual(["male", "female", "female-1", "female-2", "female-unassigned"]);
  expect(expanded.slice(2).map(row => [row.label, row.cueIndices])).toEqual([
    ["洛天依", [0]], ["乐正绫", [1]], ["未区分", [2]],
  ]);
});

it("deduplicates a reverse selection across lanes and merges a whole singer without mutating undo state", () => {
  const project: Project = {
    version: 1, title: "Voices", language: "zh", video: "video.mp4", audio: "audio.wav", duration: 6, key: 0,
    singers: {
      "male-1": { display_name: "男声 1" },
      "male-2": { display_name: "阿明", color: "#123456" },
      "male-3": { display_name: "男声 3" },
    },
    singer_analysis: { assigned: 5, stem_by_singer: { "male-3": "female", "male-2": "female" } },
    mix_settings: { ...DEFAULT_MIX_SETTINGS, singer_gains: { "male-3": 0, "male-2": .8 }, singer_solo: ["male-3"] },
    cues: [1, 2, 3, 1, 3].map((n, start) => ({
      start, end: start + 1, role: "male", singer_id: `male-${n}`, role_source: "auto", singer_score: .7,
      tokens: [{ text: "唱", ruby: "" }], reviewed: true,
    })),
  };
  const rows = lyricTimelineRows(project, ["male"]);
  const selected = cuesInBox(rows, project.cues, .01, { x: 280, y: 180 }, { x: 110, y: 50 });
  expect([...selected]).toEqual([1, 2]);
  const batch = assignCueRole(project, selected, "male", "male-1");
  expect(batch.cues[2]).toMatchObject({ singer_id: "male-1", role_source: "manual", start: 2, end: 3 });
  expect(batch.cues[2].singer_score).toBeUndefined();
  expect(batch.cues[4]).toBe(project.cues[4]);
  const merged = mergeSinger(project, "male-3", "male-2");
  expect(merged.cues.map(c => c.singer_id)).toEqual(["male-1", "male-2", "male-2", "male-1", "male-2"]);
  expect(merged.singers).toEqual({ "male-1": project.singers!["male-1"], "male-2": project.singers!["male-2"] });
  expect(merged.singer_analysis).toEqual({ assigned: 5, stem_by_singer: { "male-2": "female" } });
  expect(project.singer_analysis?.stem_by_singer?.["male-3"]).toBe("female");
  expect(merged.mix_settings?.singer_gains).toEqual({ "male-2": .8 });
  expect(merged.mix_settings?.singer_solo).toEqual([]);
  expect(project.mix_settings?.singer_gains?.["male-3"]).toBe(0);
  expect(project.singers!["male-3"].display_name).toBe("男声 3");
  const adjusted = mergeSinger(merged, "male-1", "male-2");
  expect(singerTracksForProject(adjusted).map(track => track.singerId)).toEqual(["male-2"]);
  const solo = mergeSinger(merged, "male-2", "male-1");
  expect(lyricTimelineRows(solo, ["male"]).map(row => [row.label, row.childCount])).toEqual([["男声", 0]]);
  expect(singerTracksForProject(solo)).toEqual([]);
  const overlap = { ...project, cues: [project.cues[0], { ...project.cues[0], role: "female" as const, singer_id: "female-1" }] };
  expect(() => mergeSinger(overlap, "male-1", "female-1")).toThrow(/重叠/);
});

it("splits selected lyrics into a new singer without reusing identities or mix settings", () => {
  const project: Project = {
    version: 1, title: "Split", language: "zh", video: "video.mp4", audio: "audio.wav", duration: 4, key: 0,
    singers: { "male-1": { display_name: "阿明" }, "male-2": { display_name: "男声 5" } },
    mix_settings: { ...DEFAULT_MIX_SETTINGS, singer_gains: { "male-3": 0 } },
    cues: [1, 1, 1, 4].map((n, start) => ({
      start, end: start + 1, role: "male", singer_id: `male-${n}`, role_source: "auto", singer_score: .8,
      tokens: [{ text: "唱", ruby: "" }], reviewed: true,
    })),
  };
  const selected = new Set([1, 2]);
  const singer = nextSinger(project, "male")!;
  expect(singer).toEqual({ id: "male-6", name: "男声 6" });
  expect(() => assignCueRole(project, selected, "male", singer.id, "阿明")).toThrow(/同名/);
  const split = assignCueRole(project, selected, "male", singer.id, "  阿杰  ");
  expect(split.singers?.[singer.id]).toEqual({ display_name: "阿杰" });
  expect(split.cues.map(cue => cue.singer_id)).toEqual(["male-1", "male-6", "male-6", "male-4"]);
  expect(split.cues[1]).toMatchObject({ role_source: "manual", start: 1, end: 2, reviewed: true });
  expect(split.cues[1].singer_score).toBeUndefined();
  expect(split.cues[0]).toBe(project.cues[0]);
  expect(project.singers?.[singer.id]).toBeUndefined();
  expect(nextSinger(split, "male")?.id).toBe("male-7");
  const merged = mergeSinger(split, singer.id, "male-1");
  expect(merged.cues.map(cue => cue.singer_id)).toEqual(project.cues.map(cue => cue.singer_id));
  expect(merged.singers).toEqual(project.singers);
  const unassigned = { ...project, singers: {}, cues: project.cues.map(({ singer_id, ...cue }) => cue) };
  expect(nextSinger(unassigned, "male")).toEqual({ id: "male-1", name: "男声" });
  const single = assignCueRole(unassigned, selected, "male", "male-1");
  const pair = assignCueRole(single, new Set([0]), "male", "male-2");
  expect(single.singers?.["male-1"].display_name).toBe("男声");
  expect(pair.singers).toEqual({ "male-1": { display_name: "男声 1" }, "male-2": { display_name: "男声 2" } });
  expect(mergeSinger(pair, "male-1", "male-2").singers).toEqual({ "male-2": { display_name: "男声" } });
  const first = assignCueRole(unassigned, selected, "male", "male-1", "阿明");
  expect(lyricTimelineRows(first, ["male"]).map(row => row.label)).toEqual(["男声", "阿明", "未区分"]);
  const full = Object.fromEntries(Array.from({ length: 40 }, (_, i) => [`male-${i + 1}`, { display_name: String(i) }]));
  expect(nextSinger({ ...project, singers: full }, "female")).toBeUndefined();
});

it("places harmony cues onto a dedicated harmony overview row separate from lead singer lanes", () => {
  const project: Pick<Project, "cues" | "singers"> = {
    cues: [
      { role: "female", singer_id: "female-1", start: 20.46, end: 24.72, tokens: [{ text: "进土壤", ruby: "" }], reviewed: true },
      { start: 22.72, end: 25.08, tokens: [{ text: "(Bora sana, Bora sana)", ruby: "" }], reviewed: true },
      { role: "female", singer_id: "female-1", start: 25.2, end: 26.8, tokens: [{ text: "我的朋友", ruby: "" }], reviewed: true },
    ],
    singers: { "female-1": { display_name: "女声 1" } },
  };
  const rows = lyricTimelineRows(project, []);
  expect(rows.map(r => [r.id, r.label, r.cueIndices])).toEqual([
    ["female", "女声", [0, 2]],
    ["harmony", "和声", [1]],
  ]);
});

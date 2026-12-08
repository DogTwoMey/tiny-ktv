import { expect, it } from "vitest";
import { lyricTimelineRows, timelineFollowScrollLeft, timelineScrollLeft, timelineTickStep } from "./features/studio/timelineView";
import type { Project } from "./types";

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

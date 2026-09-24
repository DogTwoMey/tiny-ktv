import { expect, it } from "vitest";
import { timelineScrollLeft, timelineTickStep } from "./timelineView";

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

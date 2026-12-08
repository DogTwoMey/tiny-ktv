import { expect, it } from "vitest";
import { outputTime, type OutputState } from "./OutputReceiver";
it("bounds remote playback to heartbeat freshness and media duration", () => {
  const state = { time: 12, playing: true, rate: 1.25, stale: false, server_time: 100, updated_at: 99 } as OutputState;
  expect(outputTime(state, 2)).toBe(14.5);
  expect(outputTime(state, 20)).toBe(23.25);
  expect(outputTime({ ...state, stale: true }, 2)).toBe(12);
  expect(outputTime({ ...state, playing: false }, 2)).toBe(12);
  expect(outputTime(state, 2, -.2)).toBe(14.3);
  expect(outputTime({ ...state, time: 0, playing: false }, 0, -2)).toBe(0);
  expect(outputTime(state, 2, NaN)).toBe(14.5);
});

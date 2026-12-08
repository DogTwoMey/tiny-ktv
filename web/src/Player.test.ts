import { expect, it } from "vitest";
import { playbackShortcut, seekPlayback } from "./Player";

function key(value: string, overrides: Record<string, unknown> = {}) {
  return {
    key: value, target: { closest: () => null }, defaultPrevented: false,
    altKey: false, ctrlKey: false, metaKey: false, shiftKey: false,
    isComposing: false, repeat: false, ...overrides,
  } as unknown as KeyboardEvent;
}

it("maps playback keys and leaves focused controls alone", () => {
  expect(playbackShortcut(key("ArrowLeft"))).toBe(-5);
  expect(playbackShortcut(key("ArrowRight"))).toBe(5);
  expect(playbackShortcut(key("ArrowLeft", { shiftKey: true }))).toBe(-1);
  expect(playbackShortcut(key("ArrowRight", { shiftKey: true }))).toBe(1);
  expect(playbackShortcut(key(" "))).toBe("toggle");
  expect(playbackShortcut(key(" ", { shiftKey: true }))).toBeNull();
  expect(playbackShortcut(key(" ", { repeat: true }))).toBeNull();
  expect(playbackShortcut(key("ArrowLeft", { target: { closest: () => ({}) } }))).toBeNull();
  expect(
    playbackShortcut(
      key(" ", {
        target: { closest: (sel: string) => (sel.includes("button:not([data-playback-passthrough])") ? null : {}) },
      }),
    ),
  ).toBe("toggle");
  expect(playbackShortcut(key("ArrowRight", { defaultPrevented: true }))).toBeNull();
});

it("clamps seeking and keeps original audio synchronized", () => {
  const video = { currentTime: 2, duration: 12 } as HTMLVideoElement;
  const audio = { currentTime: 2 } as HTMLAudioElement;
  expect(seekPlayback(video, audio, -5)).toBe(0);
  expect(audio.currentTime).toBe(0);
  expect(seekPlayback(video, audio, 5)).toBe(5);
  expect(seekPlayback(video, audio, 50)).toBe(12);
  expect(audio.currentTime).toBe(12);
});

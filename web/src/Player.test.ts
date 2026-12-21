import React, { useState } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { expect, it, vi } from "vitest";
import FullscreenControls from "./FullscreenControls";
import Player, { playbackShortcut, releaseMediaSockets, seekPlayback } from "./Player";
import { updateBookmarks } from "./features/studio/PracticeBookmarks";
import { defaults, type Asset, type Project } from "./types";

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

it("keeps playback shortcuts active when a fullscreen stage button has focus", () => {
  const html = renderToStaticMarkup(React.createElement(Player, {
    asset: { id: "video", title: "Video", kind: "video", created_at: 1 },
    settings: defaults,
  }));
  for (const label of ["全屏欢唱", "播放歌曲"]) {
    const button = html.match(new RegExp(`<button[^>]*aria-label="${label}"[^>]*>`))?.[0];
    expect(button).toContain("data-playback-passthrough");
  }
});

it("aligns fullscreen lyric blocks with media time and clips both ends", () => {
  const project: Project = {
    version: 1, title: "Test", language: "zh", duration: 10, key: 0, video: "", audio: "",
    cues: [
      { start: 0, end: 3, tokens: [{ text: "第一句", ruby: "" }], role: "male", reviewed: true },
      { start: 2, end: 10, tokens: [{ text: "第二句", ruby: "" }], role: "female", reviewed: true },
    ],
  };
  const render = (offset: number, duration = 10) => renderToStaticMarkup(React.createElement(FullscreenControls, {
    project, offset, duration, time: 3, playing: true, volume: 0.6, onToggle: vi.fn(), onSeek: vi.fn(), onVolume: vi.fn(),
  }));
  const html = render(1);
  expect(html).toContain('aria-label="全屏播放进度"');
  expect(html).toContain('aria-label="全屏音量"');
  expect(html).toContain("left:10%;width:30%;background-color:#78C8FF");
  expect(html).toContain("left:30%;width:70%;background-color:#FF91C3");
  expect(render(-1)).toContain("left:0%;width:20%");
  expect(render(0, 0)).not.toContain("fullscreen-cues");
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

it("releases HTTP/1.1 media sockets and clears WebAudio element bindings on teardown", () => {
  const makeMedia = () =>
    ({
      pause: vi.fn(),
      removeAttribute: vi.fn(),
      load: vi.fn(),
    }) as unknown as HTMLMediaElement;

  const video = makeMedia();
  const audition = makeMedia();
  const instrumental = makeMedia();
  const gains = new Map<HTMLMediaElement, unknown>([
    [video, {}],
    [instrumental, {}],
  ]);

  releaseMediaSockets([video, audition, instrumental], gains);

  for (const media of [video, audition, instrumental]) {
    expect(media.pause).toHaveBeenCalledTimes(1);
    expect(media.removeAttribute).toHaveBeenCalledWith("src");
    expect(media.load).toHaveBeenCalledTimes(1);
  }
  expect(gains.size).toBe(0);
});

function findElementsByType(node: unknown, tag: string, found: React.ReactElement[] = []): React.ReactElement[] {
  if (!node) return found;
  if (Array.isArray(node)) {
    for (const child of node) findElementsByType(child, tag, found);
    return found;
  }
  if (React.isValidElement(node)) {
    if (node.type === tag) found.push(node);
    const props = node.props as { children?: unknown };
    if (props?.children) findElementsByType(props.children, tag, found);
  }
  return found;
}

it("keeps video and audition callback refs stable across Player re-renders so src is not wiped", () => {
  const asset: Asset = {
    id: "11111111111111111111111111111111",
    title: "初夏夜航【双人合唱版】",
    kind: "project",
    created_at: 1,
  };
  const project: Project = {
    version: 1,
    title: asset.title,
    language: "zh",
    duration: 279.08,
    key: 0,
    video: "video.m4s",
    audio: "audio.wav",
    cues: [],
    separation_mode: "all",
  };

  const videoRefs: Array<((node: HTMLVideoElement | null) => void) | undefined> = [];
  const auditionRefs: Array<((node: HTMLAudioElement | null) => void) | undefined> = [];

  function RerenderHarness() {
    const [step, setStep] = useState(0);
    if (step === 0) setStep(1);
    const tree = Player({ asset, project, settings: defaults });
    const videos = findElementsByType(tree, "video");
    const audios = findElementsByType(tree, "audio");
    videoRefs.push((videos[0]?.props as { ref?: (node: HTMLVideoElement | null) => void })?.ref);
    auditionRefs.push((audios[0]?.props as { ref?: (node: HTMLAudioElement | null) => void })?.ref);
    return tree;
  }

  renderToStaticMarkup(React.createElement(RerenderHarness));
  expect(videoRefs).toHaveLength(2);
  expect(auditionRefs).toHaveLength(2);

  const mockVideo = {
    src: "/api/assets/11111111111111111111111111111111/media",
    pause: vi.fn(),
    removeAttribute: vi.fn(function (this: { src: string }, attr: string) {
      if (attr === "src") this.src = "";
    }),
    load: vi.fn(),
  } as unknown as HTMLVideoElement;

  const mockAudition = {
    src: "/api/assets/11111111111111111111111111111111/audio",
    pause: vi.fn(),
    removeAttribute: vi.fn(function (this: { src: string }, attr: string) {
      if (attr === "src") this.src = "";
    }),
    load: vi.fn(),
  } as unknown as HTMLAudioElement;

  // Simulate React commit phase across render 1 -> render 2 -> unmount
  videoRefs[0]?.(mockVideo);
  auditionRefs[0]?.(mockAudition);
  if (videoRefs[1] !== videoRefs[0]) {
    videoRefs[0]?.(null);
    videoRefs[1]?.(mockVideo);
  }
  if (auditionRefs[1] !== auditionRefs[0]) {
    auditionRefs[0]?.(null);
    auditionRefs[1]?.(mockAudition);
  }

  // Re-rendering Player must NOT tear down active media elements or strip their src!
  expect(videoRefs[1]).toBe(videoRefs[0]);
  expect(auditionRefs[1]).toBe(auditionRefs[0]);
  expect(mockVideo.removeAttribute).not.toHaveBeenCalled();
  expect(mockVideo.pause).not.toHaveBeenCalled();
  expect(mockVideo.src).toContain("/media");
  expect(mockAudition.removeAttribute).not.toHaveBeenCalled();

  // Real unmount (null) MUST release sockets
  videoRefs[1]?.(null);
  auditionRefs[1]?.(null);
  expect(mockVideo.removeAttribute).toHaveBeenCalledWith("src");
  expect(mockVideo.load).toHaveBeenCalledTimes(1);
  expect(mockAudition.removeAttribute).toHaveBeenCalledWith("src");
  expect(mockAudition.load).toHaveBeenCalledTimes(1);
});

it("edits the selected practice range without changing other bookmarks or accepting invalid ranges", () => {
  const base = { id: "", name: "副歌", start: 10, end: 12, rate: 1, repeats: 2, count_in: 4, bpm: 120, rest: 0 };
  const [created] = updateBookmarks([], base, 20);
  const other = { ...base, id: "second" };
  const saved = updateBookmarks([created, other], { ...created, name: "  间奏  ", start: 9, rate: 0.8 }, 20);
  expect(saved).toEqual([{ ...created, name: "间奏", start: 9, rate: 0.8 }, other]);
  expect(created.id).toBeTruthy();
  expect(() => updateBookmarks([], { ...base, end: 22 }, 20)).toThrow();
  expect(() => updateBookmarks([], { ...base, repeats: 0 }, 20)).toThrow();
  expect(() => updateBookmarks([], created, 20)).toThrow();
});

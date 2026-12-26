import { expect, it, vi } from "vitest";
import {
  applyTrackPreset,
  effectiveTrackVolumes,
  exportSingerMix,
  exportTrackGains,
  practiceDelay,
  singerTracksForProject,
  syncTrackAudio,
  trackPresets,
  type TrackMixState,
} from "./trackAudio";

const tracks: TrackMixState[] = [
  { id: "source", gain: 0.8, muted: false, solo: false },
  { id: "instrumental", gain: 0.6, muted: false, solo: false },
  { id: "male", gain: 1, muted: false, solo: false },
];

function audio(time = 0) {
  const node = { currentTime: time, volume: 1, playbackRate: 1, paused: true } as HTMLAudioElement;
  node.pause = vi.fn(() => Object.assign(node, { paused: true }));
  node.play = vi.fn(() => {
    Object.assign(node, { paused: false });
    return Promise.resolve();
  });
  return node;
}

it("applies mute, solo and linear gain without changing track state", () => {
  expect(effectiveTrackVolumes(tracks, 0.5)).toEqual({ source: 0.4, instrumental: 0.3, male: 0.5 });
  expect(effectiveTrackVolumes([{ ...tracks[0], solo: true }, tracks[1], tracks[2]], 1))
    .toEqual({ source: 0.8, instrumental: 0, male: 0 });
  expect(effectiveTrackVolumes([{ ...tracks[0], solo: true, muted: true }, tracks[1], tracks[2]], 1))
    .toEqual({ source: 0, instrumental: 0, male: 0 });
  expect(tracks[0].solo).toBe(false);
});

it("switches original and accompaniment while retaining per-track gain", () => {
  const original = applyTrackPreset(tracks, "original");
  expect(original.map((track) => track.muted)).toEqual([false, true, true]);
  expect(original.map((track) => track.gain)).toEqual([0.8, 0.6, 1]);
  expect(applyTrackPreset(original, "instrumental").map((track) => track.muted))
    .toEqual([true, false, true]);
});

it("exports only audible available tracks with linear gain converted to decibels", () => {
  expect(exportTrackGains([{ ...tracks[0], muted: true }, { ...tracks[1], solo: true }, tracks[2]], ["source", "instrumental", "male", "female"]))
    .toEqual({ instrumental: -4.4 });
  expect(exportTrackGains([{ ...tracks[0], gain: 0 }, { ...tracks[1], gain: 0.5 }], ["source", "instrumental"]))
    .toEqual({ instrumental: -6 });
});

it("synchronizes active stems to video and pauses muted tracks", () => {
  const video = { currentTime: 12, paused: false, ended: false, playbackRate: 1.25 } as HTMLMediaElement;
  const source = audio(10);
  const instrumental = audio(10);
  const elements = { source, instrumental };
  syncTrackAudio(video, elements, tracks.slice(0, 2), 0.5);
  expect(source.currentTime).toBe(12);
  expect(source.volume).toBeCloseTo(0.4);
  expect(source.playbackRate).toBe(1.25);
  expect(source.play).toHaveBeenCalledOnce();
  expect(instrumental.play).toHaveBeenCalledOnce();

  video.currentTime = 12.1;
  syncTrackAudio(video, elements, tracks.slice(0, 2), 0.5);
  expect(source.currentTime).toBe(12);
  video.currentTime = 15;
  syncTrackAudio(video, elements, applyTrackPreset(tracks, "instrumental"), 0.5, { forceSeek: true });
  expect(source.paused).toBe(true);
  expect(source.currentTime).toBe(12);
  expect(instrumental.currentTime).toBe(15);
  expect(instrumental.volume).toBeCloseTo(0.3);
});

it("can re-enable a stem after muting cancels its pending start", async () => {
  const video = { currentTime: 4, paused: false, ended: false, playbackRate: 1 } as HTMLMediaElement;
  const source = audio(4);
  let rejectStart: (cause: Error) => void = () => {};
  source.play = vi.fn(() => new Promise<void>((_, reject) => { rejectStart = reject; }));
  syncTrackAudio(video, { source }, tracks.slice(0, 1), 1);
  syncTrackAudio(video, { source }, [{ ...tracks[0], muted: true }], 1);
  syncTrackAudio(video, { source }, tracks.slice(0, 1), 1);
  rejectStart(new Error("play interrupted"));
  await new Promise((resolve) => setTimeout(resolve, 0));
  syncTrackAudio(video, { source }, tracks.slice(0, 1), 1);
  expect(source.play).toHaveBeenCalledTimes(2);
});

it("retries one failed stem after it is turned off and back on", async () => {
  const video = { currentTime: 8, paused: false, ended: false, playbackRate: 1 } as HTMLMediaElement;
  const source = audio(8);
  const onError = vi.fn();
  source.play = vi.fn().mockRejectedValueOnce(new Error("temporary load failure"))
    .mockResolvedValue(undefined);
  syncTrackAudio(video, { source }, tracks.slice(0, 1), 1, { onError });
  await new Promise((resolve) => setTimeout(resolve, 0));
  syncTrackAudio(video, { source }, tracks.slice(0, 1), 1, { onError });
  expect(source.play).toHaveBeenCalledTimes(1);
  expect(onError).toHaveBeenCalledOnce();
  syncTrackAudio(video, { source }, [{ ...tracks[0], muted: true }], 1);
  syncTrackAudio(video, { source }, tracks.slice(0, 1), 1, { onError });
  expect(source.play).toHaveBeenCalledTimes(2);
});

it("seeks only audible stems and catches up a newly enabled stem", () => {
  const video = { currentTime: 22, paused: false, ended: false, playbackRate: 1 } as HTMLMediaElement;
  const source = audio(0);
  syncTrackAudio(video, { source }, [{ ...tracks[0], muted: true }], 1, { forceSeek: true });
  expect(source.currentTime).toBe(0);
  syncTrackAudio(video, { source }, tracks.slice(0, 1), 1);
  expect(source.currentTime).toBe(22);
});

it("lets delayed seek decoding finish and settles clock drift without repeated seeks", async () => {
  for (const rate of [.5, 1, 1.5]) {
    let elapsed = 0, resumeAt = 0, position = 0, seeks = 0, speed = 1, rateChanges = 0;
    const video = { currentTime: 29.495, paused: false, ended: false, playbackRate: rate } as HTMLMediaElement;
    const source = audio();
    Object.defineProperties(source, {
      currentTime: { get: () => position, set: (value: number) => { position = value; resumeAt = elapsed + .35; seeks++; } },
      seeking: { get: () => elapsed < resumeAt },
      playbackRate: { get: () => speed, set: (value: number) => { speed = value; rateChanges++; } },
    });
    syncTrackAudio(video, { source }, tracks.slice(0, 1), 1, { forceSeek: true });
    await Promise.resolve();
    rateChanges = 0;
    for (let frame = 0; frame < 480; frame++) {
      elapsed += 1 / 60;
      video.currentTime += rate / 60;
      if (!source.paused && !source.seeking) position += source.playbackRate / 60;
      syncTrackAudio(video, { source }, tracks.slice(0, 1), 1);
      expect(source.playbackRate).toBeGreaterThanOrEqual(rate * .95);
      expect(source.playbackRate).toBeLessThanOrEqual(rate * 1.05);
    }
    expect(seeks).toBe(1);
    expect(rateChanges).toBeLessThanOrEqual(2);
    expect(Math.abs(video.currentTime - source.currentTime)).toBeLessThan(.08);
    video.currentTime = 45;
    syncTrackAudio(video, { source }, tracks.slice(0, 1), 1, { forceSeek: true });
    expect(source.currentTime).toBe(45);
    video.currentTime = 20;
    syncTrackAudio(video, { source }, tracks.slice(0, 1), 1, { forceSeek: true });
    expect(source.currentTime).toBe(20);
  }
});

it("keeps native audio speed stable across small playback clock fluctuations", () => {
  const video = { currentTime: 60, paused: false, ended: false, seeking: false, readyState: 4, playbackRate: 1 } as HTMLMediaElement;
  const source = audio(60);
  Object.assign(source, { paused: false });
  let speed = 1;
  const setRate = vi.fn((value: number) => { speed = value; });
  Object.defineProperty(source, "playbackRate", { get: () => speed, set: setRate });
  for (const drift of [.126, .153, .154, .102, .084, .126, .24, .226, .212, .195, .151, .178, .132, .119, .075]) {
    video.currentTime += .1;
    source.currentTime = video.currentTime - drift;
    syncTrackAudio(video, { source }, tracks.slice(0, 1), 1);
  }
  expect(setRate).not.toHaveBeenCalled();
  expect(source.playbackRate).toBe(1);
});

const singerTracks: TrackMixState[] = [
  { id: "instrumental", gain: 1, muted: false, solo: false },
  { id: "female", gain: .8, muted: false, solo: false, unassignedSegments: [{ start: 7, end: 8 }] },
  { id: "singer:female-1", parentId: "female", singerId: "female-1", gain: .3, muted: false, solo: false, segments: [{ start: 2, end: 5 }, { start: 7, end: 9 }] },
  { id: "singer:female-2", parentId: "female", singerId: "female-2", gain: .6, muted: false, solo: false, segments: [{ start: 4, end: 6 }] },
];

it("groups recognized singers under their gender and keeps separate lyric intervals", () => {
  const cues = [
    { start: 1, end: 2, role: "female" as const, singer_id: "female-1", tokens: [], reviewed: false },
    { start: 4, end: 5, role: "female" as const, singer_id: "female-1", tokens: [], reviewed: false },
    { start: 5, end: 6, role: "female" as const, singer_id: "female-2", tokens: [], reviewed: false },
    { start: 6, end: 7, role: "duet" as const, tokens: [], reviewed: false },
  ];
  const grouped = singerTracksForProject({ cues, singer_mode: "voices" });
  expect(grouped).toHaveLength(2);
  expect(grouped[0]).toMatchObject({ parentId: "female", singerId: "female-1", gain: 1, muted: false, segments: [{ start: 1, end: 2 }, { start: 4, end: 5 }] });
});

it("uses the physical stem for shared singer controls without changing the singer IDs", () => {
  const cues = [
    { start: 1, end: 3, role: "male" as const, singer_id: "male-1", tokens: [], reviewed: false },
    { start: 2, end: 4, role: "female" as const, singer_id: "female-1", tokens: [], reviewed: false },
    { start: 4, end: 5, role: "male" as const, singer_id: "male-2", tokens: [], reviewed: false },
  ];
  const project = { cues, singer_analysis: { stem_by_singer: { "male-1": "female" as const } } };
  expect(singerTracksForProject({ ...project, cues: [cues[0]] })).toMatchObject([{ singerId: "male-1", parentId: "female" }]);
  const singers = singerTracksForProject(project);
  expect(singers.map(track => [track.singerId, track.parentId])).toEqual([["male-1", "female"], ["female-1", "female"]]);
  const parents = ["male", "female"].map(id => ({ id, gain: 1, muted: false, solo: false }));
  const mix: TrackMixState[] = [...parents, { ...singers[0], gain: .3 }, singers[1]];
  expect(effectiveTrackVolumes(mix, 1, 1)).toEqual({ male: 1, female: .3 });
  expect(effectiveTrackVolumes(mix, 1, 2)).toEqual({ male: 1, female: 1 });
  const solo = mix.map(track => track.singerId === "male-1" ? { ...track, solo: true } : track);
  expect(effectiveTrackVolumes(solo, 1, 2)).toEqual({ male: 0, female: .3 });
  expect(effectiveTrackVolumes(solo, 1, 3)).toEqual({ male: 0, female: 0 });
  expect(exportTrackGains(solo, ["male", "female"])).toEqual({ female: 0 });
  expect(exportSingerMix(solo)).toEqual({ singerGains: { "male-1": .3, "female-1": 0 }, singerSolo: ["male-1"] });
  const fallback = singerTracksForProject({ ...project, stems: { male: "male.wav" } });
  expect(fallback.map(track => track.parentId)).toEqual(["male", "male"]);
});

it("applies child gain once to the shared stem and preserves gaps, overlaps and unassigned voices", () => {
  expect(effectiveTrackVolumes(singerTracks, 1, 1)).toEqual({ instrumental: 1, female: .8 });
  expect(effectiveTrackVolumes(singerTracks, 1, 2).female).toBeCloseTo(.24);
  expect(effectiveTrackVolumes(singerTracks, 1, 4).female).toBeCloseTo(.48);
  expect(effectiveTrackVolumes(singerTracks, 1, 6).female).toBe(.8);
  expect(effectiveTrackVolumes(singerTracks, 1, 7).female).toBe(.8);
  expect(effectiveTrackVolumes(singerTracks, 1, 8).female).toBeCloseTo(.24);
  const muted = singerTracks.map(track => track.singerId === "female-1" ? { ...track, muted: true } : track);
  expect(effectiveTrackVolumes(muted, 1, 2).female).toBe(0);
  expect(effectiveTrackVolumes(muted, 1, 4).female).toBeCloseTo(.48);
  const parentMuted = singerTracks.map(track => track.id === "female" ? { ...track, muted: true } : track);
  expect(effectiveTrackVolumes(parentMuted, 1, 4).female).toBe(0);
});

it("isolates a singer's intervals while parent solo selects the whole group", () => {
  const solo = singerTracks.map(track => track.singerId === "female-1" ? { ...track, solo: true } : track);
  expect(effectiveTrackVolumes(solo, 1, 1)).toEqual({ instrumental: 0, female: 0 });
  expect(effectiveTrackVolumes(solo, 1, 2).female).toBeCloseTo(.24);
  expect(effectiveTrackVolumes(solo, 1, 5).female).toBe(0);
  expect(effectiveTrackVolumes(solo, 1, 7).female).toBeCloseTo(.24);
  const groupSolo = solo.map(track => track.id === "female" ? { ...track, solo: true } : track);
  expect(effectiveTrackVolumes(groupSolo, 1, 1).female).toBe(.8);
  expect(effectiveTrackVolumes(groupSolo, 1, 5).female).toBeCloseTo(.48);
});

it("exports independent parent and child gains with solo gap behavior", () => {
  const solo = singerTracks.map(track => track.singerId === "female-1" ? { ...track, solo: true } : track);
  expect(exportTrackGains(solo, ["instrumental", "female"])).toEqual({ female: -1.9 });
  expect(exportSingerMix(solo)).toEqual({ singerGains: { "female-1": .3, "female-2": 0 }, singerSolo: ["female-1"] });
  expect(exportSingerMix(singerTracks.map(track => ({ ...track, gain: 1 })))).toEqual({ singerGains: {}, singerSolo: [] });
  const preset = applyTrackPreset(solo, "instrumental");
  expect(preset[2]).toMatchObject({ gain: .3, muted: false, solo: false });
});

it("updates one physical audio element as playback enters different singer intervals", () => {
  const video = { currentTime: 2, paused: false, ended: false, playbackRate: 1 } as HTMLMediaElement;
  const female = audio(2);
  const childAudio = audio(2);
  syncTrackAudio(video, { female, "singer:female-1": childAudio }, singerTracks, 1);
  expect(female.volume).toBeCloseTo(.24);
  expect(childAudio.play).not.toHaveBeenCalled();
  video.currentTime = 4;
  syncTrackAudio(video, { female }, singerTracks, 1, { forceSeek: true });
  expect(female.volume).toBeCloseTo(.48);
  expect(female.currentTime).toBe(4);
  expect(female.play).toHaveBeenCalledOnce();
});


it("preserves positive track gain for recipe export and Web Audio playback", () => {
  const tracks = [{ id: "source", gain: 10 ** (12 / 20), muted: false, solo: false }];
  expect(exportTrackGains(tracks, ["source"])).toEqual({ source: 12 });
  const media = { currentTime: 1, paused: true, ended: false, playbackRate: 1 } as HTMLMediaElement;
  const source = audio(1);
  const setVolume = vi.fn();
  syncTrackAudio(media, { source }, tracks, .5, { setVolume });
  expect(setVolume).toHaveBeenCalledWith(source, expect.closeTo(10 ** (12 / 20) * .5));
  expect(exportTrackGains(tracks, ["source"])).toEqual({ source: 12 });
});

it("supports an independent harmony stem with individual mute, solo and accompaniment+harmony preset", () => {
  expect(trackPresets.find((preset) => preset.label === "带和声伴奏")).toEqual({
    label: "带和声伴奏",
    ids: ["instrumental", "harmony"],
  });
  const mix: TrackMixState[] = [
    { id: "instrumental", gain: 1, muted: false, solo: false },
    { id: "harmony", gain: 0.8, muted: false, solo: false },
    { id: "vocals", gain: 1, muted: true, solo: false },
  ];
  expect(effectiveTrackVolumes(mix, 1)).toEqual({ instrumental: 1, harmony: 0.8, vocals: 0 });
  const harmonyMuted = mix.map((track) => (track.id === "harmony" ? { ...track, muted: true } : track));
  expect(effectiveTrackVolumes(harmonyMuted, 1)).toEqual({ instrumental: 1, harmony: 0, vocals: 0 });
  expect(exportTrackGains(harmonyMuted, ["instrumental", "harmony", "vocals"])).toEqual({ instrumental: 0 });
  const harmonySolo = mix.map((track) => (track.id === "harmony" ? { ...track, solo: true } : track));
  expect(effectiveTrackVolumes(harmonySolo, 1)).toEqual({ instrumental: 0, harmony: 0.8, vocals: 0 });
});

it("uses practice tempo for count-in and real seconds for rest", () => {
  const settings = { count_in: 4, bpm: 120, rate: 0.5, rest: 3 };
  expect(practiceDelay(settings, true)).toBe(4);
  expect(practiceDelay(settings, false)).toBe(7);
  expect(() => practiceDelay({ ...settings, rate: NaN }, true)).toThrow();
});

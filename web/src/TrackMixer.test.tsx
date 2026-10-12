import { expect, it } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";
import TrackMixer, { waveformPath, type TrackRow } from "./TrackMixer";

it("shows real and unavailable tracks with accessible mixer controls", () => {
  const tracks: TrackRow[] = [
    { id: "instrumental", label: "伴奏", color: "#79aacc", available: true, peaks: [0, .5, 1], segments: [{ start: 2, end: 4, label: "歌手甲", color: "#123456" }], muted: true, solo: false, gain: .7 },
    { id: "male", label: "男声", color: "#78c8ff", available: false, muted: false, solo: false, gain: 1 },
  ];
  const html = renderToStaticMarkup(<TrackMixer tracks={tracks} time={5} duration={10} onSeek={() => {}} onToggleMute={() => {}} onToggleSolo={() => {}} onGainChange={() => {}} />);
  expect(html).toContain('aria-label="伴奏静音" aria-pressed="true"');
  expect(html).toContain('aria-label="伴奏独奏" aria-pressed="false"');
  expect(html).toContain('aria-label="伴奏波形定位" aria-valuemin="0" aria-valuemax="10" aria-valuenow="5"');
  expect(html).toContain('left:50%');
  expect(html).toContain('title="歌手甲" aria-label="歌手甲" style="left:20%;width:20%;background-color:#123456"');
  expect(html).toContain('aria-label="男声静音" aria-pressed="false" disabled=""');
  expect(html).toContain("未生成");
});

it("bounds waveform bars to the track lane", () => {
  expect(waveformPath([0, 1, 100, Number.NaN])).toBe("M0.5 19v2 M1.5 2v36 M2.5 2v36 M3.5 19v2");
});

it("starts singer controls collapsed under their gender with accessible expansion and interval waveforms", () => {
  const child = { id: "singer:female-1", label: "角色甲", color: "#ff91c3", available: true,
    peaks: [0, .5, 1], segments: [{ start: 2, end: 4, label: "角色甲", color: "#ff91c3" }], muted: false, solo: false, gain: .5 };
  const parent = { ...child, id: "female", label: "女声", children: [child, { ...child, id: "singer:female-2", label: "角色乙" }] };
  const html = renderToStaticMarkup(<TrackMixer tracks={[parent]} time={0} duration={10} onSeek={() => {}} onToggleMute={() => {}} onToggleSolo={() => {}} onGainChange={() => {}} />);
  expect(html).toContain('aria-label="女声角色片段" aria-expanded="false"');
  expect(html).toMatch(/aria-label="女声角色片段"[^>]*><span class="track-mixer-swatch"/);
  expect(html).toMatch(/class="track-mixer-children" id="[^"]+" hidden=""/);
  expect(html).toContain('aria-label="角色甲静音"');
  expect(html).toContain('aria-label="角色乙音量"');
  expect(html).toContain('clipPathUnits="objectBoundingBox"');
  expect(html).toContain('<rect x="0.2" y="0" width="0.2" height="1"');
});

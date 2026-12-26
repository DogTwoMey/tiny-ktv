import { renderToStaticMarkup } from "react-dom/server";
import { expect, it } from "vitest";
import CountInControls, { DEFAULT_COUNT_IN, prepareCountIn } from "./features/CountInControls";
import { exportTitle } from "./features/ExportList";
import { DEFAULT_MIX_SETTINGS, type Asset } from "./types";

const project: Asset = { id: "song", kind: "project", title: "歌曲", created_at: 0 };
const mix = { ...DEFAULT_MIX_SETTINGS, bpm: 90, tempo: 1.25 };
const bars = { ...DEFAULT_COUNT_IN, mode: "bars", beats: "6", unit: 8, extra: "2" } as const;
const timed = { ...DEFAULT_COUNT_IN, mode: "seconds", seconds: "2.5" } as const;

it("previews compound meter at export speed and labels the saved version", () => {
  const settings = prepareCountIn(bars, 120, mix);
  expect(settings.value).toEqual({ mode: "bars", bpm: 120, bars: 1, extra_beats: 2, beats_per_bar: 6, beat_unit: 8, metronome: true });
  const html = renderToStaticMarkup(<CountInControls settings={settings} disabled={false} onChange={() => {}} />);
  for (const label of ["预备拍", "按小节", "按秒", "AI 歌词打点", "使用内置节拍器数拍", "追加拍数", "6/8 拍", "共 8 拍，预备 1.60 秒"]) {
    expect(html).toContain(label);
  }
  const production = { mix, count_in: settings.value };
  expect(exportTitle({ ...project, kind: "video", production }, project)).toContain("预备 1 小节 + 2 拍（6/8，120 BPM）");
});

it("supports partial bars, fallback and manual BPM without changing the mix", () => {
  expect(prepareCountIn({ ...bars, bars: "0" }, null, mix).value).toMatchObject({ bpm: 90, bars: 0, extra_beats: 2 });
  const manual = prepareCountIn({ ...bars, bpm: "118.5", extra: "0", metronome: false }, 120, mix);
  expect(manual.value).toEqual({ mode: "bars", bpm: 118.5, bars: 1, beats_per_bar: 6, beat_unit: 8, metronome: false });
  expect(mix.bpm).toBe(90);
  expect(prepareCountIn(bars, null, DEFAULT_MIX_SETTINGS).error?.field).toBe("bpm");
});

it("omits disabled count-ins and keeps fixed seconds independent of speed", () => {
  expect(prepareCountIn(DEFAULT_COUNT_IN, 120, mix).value).toBeUndefined();
  const settings = prepareCountIn(timed, undefined, DEFAULT_MIX_SETTINGS);
  expect(settings.value).toEqual({ mode: "seconds", seconds: 2.5 });
  expect(prepareCountIn(timed, 120, mix).value).toEqual(settings.value);
  expect(exportTitle({ ...project, kind: "audio", production: { count_in: settings.value } }, project)).toContain("静音准备 2.5 秒");
});

it("checks meter, partial beats and both duration limits before export", () => {
  for (const patch of [
    { bpm: "" }, { bpm: "241" }, { bars: "" }, { bars: "1.5" }, { bars: "17" }, { beats: "13" },
    { extra: "-1" }, { extra: "6" }, { extra: "0", bars: "0" }, { extra: "1.5" },
  ]) {
    expect(prepareCountIn({ ...bars, ...patch }, 120, mix).error).toBeDefined();
  }
  const minute = { ...bars, bars: "10", unit: 4, beats: "4", extra: "0" } as const;
  expect(prepareCountIn(minute, 40, DEFAULT_MIX_SETTINGS).summary).toContain("60.00 秒");
  expect(prepareCountIn({ ...minute, extra: "1" }, 40, DEFAULT_MIX_SETTINGS).error).toBeDefined();
  for (const seconds of ["", "0.09", "60.01"]) expect(prepareCountIn({ ...timed, seconds }, null, mix).error).toBeDefined();
});

import { expect, it, vi } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";
import CastPanel, { castVideo, watchCast } from "./features/room/CastPanel";
import { toggleStem } from "./features/room/CastExport";
import { castGroups } from "./features/room/CastPicker";
import type { Asset } from "./types";

it("maintains only the chosen screen, recovers after a missed reply and confirms a late read without replaying", async () => {
  vi.useFakeTimers();
  const state = (media_requested: boolean, CurrentTransportState = "PLAYING") =>
    Response.json({ asset_id: "export", CurrentTransportState, media_requested });
  const fetcher = vi.fn()
    .mockResolvedValueOnce(state(false))
    .mockRejectedValueOnce(new Error("offline"))
    .mockResolvedValueOnce(state(true))
    .mockResolvedValueOnce(state(true, "STOPPED"))
    .mockResolvedValueOnce(state(true, "PAUSED_PLAYBACK"))
    .mockResolvedValueOnce(Response.json({ CurrentTransportState: "PLAYING", media_requested: false }));
  vi.stubGlobal("fetch", fetcher);
  const update = vi.fn();
  const stop = watchCast("room", update);
  try {
    await vi.advanceTimersByTimeAsync(0);
    expect(update.mock.lastCall?.[0].severity).toBe("info");
    expect(update.mock.lastCall?.[0].text).toContain("等待大屏读取");
    expect(update.mock.lastCall?.[0].text).not.toContain("播放中");
    await vi.advanceTimersByTimeAsync(2500);
    expect(update.mock.lastCall?.[0].text).toContain("自动重试");
    await vi.advanceTimersByTimeAsync(3000);
    expect(update.mock.lastCall?.[0].text).toContain("已读取");
    expect(update.mock.lastCall?.[0].text).not.toContain("播放中");
    await vi.advanceTimersByTimeAsync(10_000);
    expect(update.mock.lastCall?.[0].text).toContain("已停止");
    await vi.advanceTimersByTimeAsync(10_000);
    expect(update.mock.lastCall?.[0]).toEqual({ severity: "info", text: expect.stringContaining("报告暂停") });
    await vi.advanceTimersByTimeAsync(10_000);
    expect(update.mock.lastCall?.[0]).toEqual({ severity: "info", text: expect.stringContaining("本机暂无投屏记录") });
    stop();
    await vi.advanceTimersByTimeAsync(30_000);
    expect(fetcher).toHaveBeenCalledTimes(6);
    for (const [url, options] of fetcher.mock.calls) {
      expect(url).toBe("/api/cast/control");
      expect(JSON.parse(options.body)).toEqual({ device_id: "room", action: "state" });
    }
  } finally {
    stop();
    vi.unstubAllGlobals();
    vi.useRealTimers();
  }
});

it("sends the confirmed video immediately with no stop, state check or retry", async () => {
  const fetcher = vi.fn().mockResolvedValue(Response.json({ action: "play" }));
  vi.stubGlobal("fetch", fetcher);
  try {
    await castVideo({ id: "room", name: "Room" }, "selected");
    expect(fetcher).toHaveBeenCalledTimes(1);
    const [url, options] = fetcher.mock.calls[0];
    expect(url).toBe("/api/cast");
    expect(options.method).toBe("POST");
    expect(JSON.parse(options.body)).toEqual({ device_id: "room", asset_id: "selected" });
  } finally {
    vi.unstubAllGlobals();
  }
});

const project: Asset = { id: "project", title: "Song", kind: "project", created_at: 1 };
const exported: Asset = { id: "export", title: "Song", kind: "video", created_at: 2, source_asset_id: project.id };

it("distinguishes exported mixes by singing part, speed and pitch", () => {
  const video = (id: string, gains: Record<string, number>) => ({
    ...exported, id, production: { mix: { gains, tempo: 0.95, key: -2 } },
  });
  const role = video("role", { instrumental: 0, male: 0, female: 0 });
  const html = renderToStaticMarkup(<CastPanel asset={project} assets={[
    video("male", { instrumental: 0, female: 0 }),
    video("female", { instrumental: 0, male: 0 }),
    video("source", { source: 0 }),
    { ...role, singers: { "male-1": { display_name: "阿明" } },
      production: { mix: { ...role.production.mix, singer_gains: { "male-1": 0 } } } },
    { ...role, id: "shared", singers: { "male-1": { display_name: "阿森" }, "female-1": { display_name: "小悦" } },
      stem_by_singer: { "male-1": "female" },
      production: { mix: { ...role.production.mix, gains: { instrumental: 0, female: 0 }, singer_solo: ["male-1"] } } },
    { ...role, id: "solo", singers: { "male-1": { display_name: "阿明" }, "male-2": { display_name: "小林" } },
      production: { mix: { ...role.production.mix, singer_solo: ["male-1"] } } },
  ]} />);
  expect(html).toContain("唱小林 · 0.95× · -2 半音 · Song");
  expect(html).toContain("唱小悦 · 0.95× · -2 半音 · Song");
  for (const part of ["唱男声", "唱女声", "原唱", "唱阿明"]) {
    expect(html).toContain(part + " · 0.95× · -2 半音 · Song");
  }
});

it("offers casting for an exported video when the singing queue still selects its project", () => {
  const html = renderToStaticMarkup(<CastPanel asset={project} assets={[exported, project]} />);
  expect(html).toContain("投屏所选成片");
  expect(html).toContain('aria-haspopup="dialog"');
  expect(html).toContain('name="cast_video" checked="" value="export"');
  expect(html).toContain("投屏成片");
});

it("selects the newest related MP4 and lists other playable videos for manual selection", () => {
  const newer = { ...exported, id: "newer", created_at: 3 };
  const missing = { ...exported, id: "missing", created_at: 5, readiness: ["媒体不可用"] };
  const unrelated = { ...exported, id: "other", created_at: 4, source_asset_id: "other-project" };
  const html = renderToStaticMarkup(<CastPanel asset={project} assets={[exported, unrelated, missing, newer, project]} />);
  expect(html).toContain('name="cast_video" checked="" value="newer"');
  expect(html).toContain("独立视频");
  expect(html).toContain("批量删除");
  expect(html).toContain("删除成品");
  expect(castGroups([exported, unrelated, missing, newer, project], project)).toEqual([
    { project, videos: [newer, exported] }, { project: unrelated, videos: [unrelated] },
  ]);
  expect(renderToStaticMarkup(<CastPanel asset={exported} assets={[exported, newer]} />))
    .toContain('name="cast_video" checked="" value="export"');
});

it("offers live export for an empty project even when a different song has a video", () => {
  const empty = { ...project, id: "empty", title: "待导出" };
  const html = renderToStaticMarkup(<CastPanel asset={empty} assets={[exported, empty, project]} />);
  expect(html).toContain("暂无成片 · 现场导出");
  expect(html).toContain("1 个成片");
  expect(html).not.toContain("投屏所选成片");
});

it("leaves unrelated videos unselected when playing standalone audio", () => {
  const audio: Asset = { id: "audio", title: "Audio", kind: "audio", created_at: 4 };
  const html = renderToStaticMarkup(<CastPanel asset={audio} assets={[audio, exported, project]} />);
  expect(html).not.toContain("投屏所选成片");
});

it("mutes by omitting stems, restores dB levels and avoids doubling a full mix", () => {
  const backing = toggleStem({ instrumental: -3, male: 0 }, "male");
  expect(backing).toEqual({ instrumental: -3 });
  expect(toggleStem(backing, "male", -2)).toEqual({ instrumental: -3, male: -2 });
  expect(toggleStem(backing, "source")).toEqual({ source: 0 });
  expect(toggleStem({ processed: 0 }, "instrumental")).toEqual({ instrumental: 0 });
  expect(toggleStem({ vocals: 0, instrumental: 0 }, "female")).toEqual({ instrumental: 0, female: 0 });
  expect(toggleStem(backing, "instrumental")).toEqual({});
});

it("explains the network requirement and keeps local video selection available", () => {
  const html = renderToStaticMarkup(<CastPanel enabled={false} asset={project} assets={[exported, project]} />);
  expect(html).toContain("启用局域网");
  expect(html).not.toContain("发现投屏设备");
  expect(html).toContain('name="cast_video" checked="" value="export"');
  expect(html).not.toContain("投屏停止");
});

it("offers a keyboard accessible image picker and a wrapping link field for room pairing", () => {
  const html = renderToStaticMarkup(<CastPanel />);
  expect(html).toContain("上传二维码图片");
  expect(html).toContain("尚未信任大屏");
  expect(html).toContain("信任此大屏");
  expect(html).toContain('type="file"');
  expect(html).toContain('accept="image/png,image/jpeg,image/webp,.png,.jpg,.jpeg,.webp"');
  expect(html).toContain('aria-label="选择包厢二维码图片"');
  expect(html).toContain("<textarea");
  expect(html).toContain("连接包厢");
  expect(html).toContain("认证和视频发送由 tiny-ktv 主机完成");
});

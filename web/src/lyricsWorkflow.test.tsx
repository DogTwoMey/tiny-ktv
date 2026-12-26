import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, expect, it, vi } from "vitest";
import { describeCompletedEditorJob } from "./jobs";
import { submitLyrics } from "./features/studio/LyricsDialogs";
import LyricsWorkbench from "./features/studio/LyricsWorkbench";
import WordTimingEditor from "./features/studio/WordTimingEditor";
import { lyricCandidates } from "./lyricSearch";
import { defaults, type Asset, type Project } from "./types";

const asset: Asset = { id: "song", title: "演唱版", kind: "project", created_at: 1 };
const project: Project = {
  version: 1, revision: "before", title: asset.title, language: "zh", video: "", audio: "", duration: 20,
  key: 0, transcription_model: "small", cues: [],
};
const reference = {
  text: "第一句\n第二句", retrieved_text: "第一句\n第二行", reviewed: true, status: "lyrics_found",
  song: "演唱版", sources: [{ title: "歌词", url: "https://example.org/lyrics" }],
};
const imported = {
  ...project, revision: "imported", reference,
  cues: reference.text.split("\n").map((text, i) => ({
    start: i * 10, end: (i + 1) * 10, reviewed: true, tokens: [{ text, ruby: "" }], alignment: { estimated: true },
  })),
};
const job = { id: "timing", operation: "align", status: "queued", asset_id: asset.id, stage: "", title: "", created_at: 1 } as const;

function context() {
  return {
    asset, project, settings: defaults, selected: 1, preflight: vi.fn(async () => true),
    persistEdits: vi.fn(async () => ({ ...project, revision: "saved" })),
    onReplaceServerProject: vi.fn(), onJob: vi.fn(),
  };
}

afterEach(() => vi.unstubAllGlobals());

it("imports the edited version before starting whole-song timing with the same review choice", async () => {
  const ctx = context();
  const fetcher = vi.fn().mockResolvedValueOnce(Response.json(imported)).mockResolvedValueOnce(Response.json(job));
  vi.stubGlobal("fetch", fetcher);
  await submitLyrics(ctx, { reference, scope: "all", trusted: true });
  expect(ctx.preflight).toHaveBeenCalledWith({ check: "align", target: asset.id }, expect.objectContaining({ assetId: asset.id }));
  expect(ctx.preflight).toHaveBeenCalledBefore(ctx.persistEdits);
  expect(ctx.persistEdits).toHaveBeenCalledBefore(fetcher);
  expect(fetcher.mock.calls.map(([url, opts]) => [url, JSON.parse(opts.body)])).toEqual([
    ["/api/assets/song/lyrics", { text: reference.text, reference, trust_master: true, format: "txt", revision: "saved" }],
    ["/api/assets/song/align", { trust_master: true, revision: "imported" }],
  ]);
  expect(ctx.onReplaceServerProject).toHaveBeenCalledWith(imported);
  expect(ctx.onJob).toHaveBeenCalledWith(job);
});

it("leaves lyrics untouched if model preparation is cancelled, an editor job is active or saving fails", async () => {
  const ctx = context();
  const fetcher = vi.fn();
  vi.stubGlobal("fetch", fetcher);
  const action = { reference, scope: "all", trusted: false } as const;
  ctx.preflight.mockResolvedValueOnce(false);
  await submitLyrics(ctx, action);
  await expect(submitLyrics({ ...ctx, activeJob: job }, action)).rejects.toThrow("当前任务");
  expect(ctx.persistEdits).not.toHaveBeenCalled();
  ctx.persistEdits.mockRejectedValueOnce(new Error("保存失败"));
  await expect(submitLyrics(ctx, action)).rejects.toThrow("保存失败");
  expect(fetcher).not.toHaveBeenCalled();
});

it("keeps a successful import on alignment error and retries just the requested timing scope", async () => {
  const ctx = context();
  const fetcher = vi.fn()
    .mockResolvedValueOnce(Response.json(imported))
    .mockResolvedValueOnce(Response.json({ detail: "任务繁忙" }, { status: 409 }))
    .mockResolvedValueOnce(Response.json(job));
  vi.stubGlobal("fetch", fetcher);
  await expect(submitLyrics(ctx, { reference, scope: "all", trusted: true })).rejects.toThrow("任务繁忙");
  expect(ctx.onReplaceServerProject).toHaveBeenCalledWith(imported);
  expect(ctx.onJob).not.toHaveBeenCalled();
  await submitLyrics({ ...ctx, project: imported, persistEdits: async () => imported }, { scope: "current", trusted: false });
  expect(fetcher.mock.calls.map(([url]) => url)).toEqual([
    "/api/assets/song/lyrics", "/api/assets/song/align", "/api/assets/song/align",
  ]);
  expect(JSON.parse(fetcher.mock.calls[2][1].body)).toEqual({ indices: [1], trust_master: false, revision: "imported" });
});

it("saves the selected line confirmation before requesting word timing at the saved revision", async () => {
  const ctx = { ...context(), project: imported, persistEdits: vi.fn(async () => imported) };
  const confirmed = { ...imported, revision: "confirmed", cues: [
    imported.cues[0], { ...imported.cues[1], alignment: undefined },
  ] };
  const fetcher = vi.fn().mockResolvedValueOnce(Response.json(confirmed)).mockResolvedValueOnce(Response.json(job));
  vi.stubGlobal("fetch", fetcher);
  await submitLyrics(ctx, { scope: "words", trusted: true });
  expect(ctx.preflight).toHaveBeenCalledWith({ check: "align-words", target: asset.id }, expect.objectContaining({ assetId: asset.id }));
  expect(ctx.preflight).toHaveBeenCalledBefore(ctx.persistEdits);
  expect(ctx.persistEdits).toHaveBeenCalledBefore(fetcher);
  expect(fetcher.mock.calls.map(([url, opts]) => [url, JSON.parse(opts.body)])).toEqual([
    ["/api/assets/song/edits", { revision: "imported", cues: confirmed.cues }],
    ["/api/assets/song/align", { indices: [1], words_only: true, revision: "confirmed" }],
  ]);
  expect(ctx.onReplaceServerProject).toHaveBeenCalledWith(confirmed, 1);
  expect(ctx.onJob).toHaveBeenCalledWith(job);

  fetcher.mockClear().mockResolvedValueOnce(Response.json(job));
  await submitLyrics({ ...ctx, project: confirmed, persistEdits: async () => confirmed }, { scope: "words", trusted: false });
  expect(fetcher).toHaveBeenCalledTimes(1);
  expect(JSON.parse(fetcher.mock.calls[0][1].body)).toEqual({ indices: [1], words_only: true, revision: "confirmed" });
  expect(describeCompletedEditorJob({ ...job, word_timing_index: 1 }, confirmed).text).toContain("起止时间已保留");
  const notice = describeCompletedEditorJob(job, { ...project, alignment: { second_pass_repaired: 2, harmony_words_aligned: 1 } });
  expect(notice.text).toContain("第二轮补打了 2 句。和声逐字打点完成 1 句。");
});

it("stops word timing if the lyric changed while preparing the model", async () => {
  const fetcher = vi.fn();
  vi.stubGlobal("fetch", fetcher);
  const ctx = { ...context(), project: imported, persistEdits: async () => ({ ...imported, cues: [...imported.cues].reverse() }) };
  await expect(submitLyrics(ctx, { scope: "words", trusted: false })).rejects.toThrow("重新确认");
  expect(fetcher).not.toHaveBeenCalled();
});

it("keeps manual imports independent of the model and writes LRC timestamps using the latest saved revision", async () => {
  const ctx = context();
  const fetcher = vi.fn().mockResolvedValueOnce(Response.json(imported)).mockResolvedValueOnce(Response.json(imported));
  vi.stubGlobal("fetch", fetcher);
  await submitLyrics(ctx, { reference, trusted: true });
  const text = "[00:03.00]<00:03.200>这<00:03.51>一<00:03.86>句<00:04.1>";
  await submitLyrics(ctx, { reference: { text, sources: [] }, trusted: false });
  expect(ctx.preflight).not.toHaveBeenCalled();
  expect(ctx.onJob).not.toHaveBeenCalled();
  expect(fetcher.mock.calls.map(([url]) => url)).toEqual(["/api/assets/song/lyrics", "/api/assets/song/lyrics"]);
  expect(JSON.parse(fetcher.mock.calls[1][1].body)).toMatchObject({ revision: "saved", text, format: "lrc" });
});

it("tracks the playing character inside a timing block and clears it in gaps", () => {
  const render = (time: number) => renderToStaticMarkup(
    <WordTimingEditor text="春风来" start={1} end={6} time={time} playing
      words={[{ text: "春风", start: 1, end: 3 }, { text: "来", start: 4, end: 6 }]}
      onChange={vi.fn()} onSeek={vi.fn()} />,
  );
  expect(render(1.2)).toMatch(/aria-current="time"[^>]*>春</);
  expect(render(2.5)).toMatch(/aria-current="time"[^>]*>风</);
  expect(render(3.5)).not.toContain('aria-current="time"');
  expect(render(4)).toMatch(/aria-current="time"[^>]*>来</);
});

it("only previews a sourced lyric and gives estimated times a direct path to timing or review", () => {
  expect(lyricCandidates(reference)).toMatchObject([{ text: reference.text, sources: reference.sources }]);
  expect(lyricCandidates({ ...reference, sources: [] })).toEqual([]);
  const html = renderToStaticMarkup(<LyricsWorkbench
    {...context()} project={imported} jobs={[]} capabilities={{ dlna: false }}
    onProjectChange={vi.fn()} onSaveStatus={vi.fn()} onDirty={vi.fn()} onOpenSettings={vi.fn()}
  />);
  expect(html).toContain("2 句歌词使用预估时间");
  expect(html).toContain("AI 自动打轴");
  expect(html).toContain("本句逐字打点");
  expect(html).toContain("核对时间轴（2）");
});

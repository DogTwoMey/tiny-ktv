import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, expect, it, vi } from "vitest";
import type { SingingQueue } from "../../party";
import { defaults, type Asset } from "../../types";
import { libraryView, type LibraryFilterState } from "../../workspace";
import { rememberGuide, shouldStartGuide } from "./GettingStarted";
import LibraryView, { renameSong } from "./LibraryView";
import { isPlayable, matchesSong } from "./songSearch";

const song: Asset = { id: "song", kind: "project", title: "星空 Live", artist: "小夏", created_at: 1 };

afterEach(() => vi.unstubAllGlobals());

it("renames only the title against the latest matching project revision", async () => {
  const fetcher = vi.fn()
    .mockResolvedValueOnce(Response.json({ revision: "v2", title: song.title, cues: [] }))
    .mockResolvedValueOnce(Response.json({ title: "星空" }))
    .mockResolvedValueOnce(Response.json({ revision: "v3", title: "另一版本" }));
  vi.stubGlobal("fetch", fetcher);
  await expect(renameSong(song, "   ")).rejects.toThrow("请输入歌名");
  expect(fetcher).not.toHaveBeenCalled();
  await renameSong(song, "  星空  ");
  expect(fetcher.mock.calls[0][0]).toBe("/api/assets/song/project");
  expect(fetcher.mock.calls[1]).toMatchObject(["/api/assets/song/edits", { method: "PUT" }]);
  expect(JSON.parse(fetcher.mock.calls[1][1].body)).toEqual({ revision: "v2", title: "星空" });
  await expect(renameSong(song, "再改名")).rejects.toThrow("另一版本");
  expect(fetcher).toHaveBeenCalledTimes(3);
});

function renderLibrary(assets: Asset[], view?: Partial<LibraryFilterState>, queue?: SingingQueue) {
  const noop = () => {};
  return renderToStaticMarkup(
    <LibraryView
      assets={assets} jobs={[]} queue={queue} view={libraryView(view)}
      settings={defaults} capabilities={{ dlna: false, sources: [] }}
      onView={noop} onSing={noop} onQueue={noop} onOpenRoom={noop} onNotice={noop} onOpenStudio={noop}
      onOpenJob={noop} onJob={noop} onOpenSettings={noop}
      preflight={async () => true} refresh={async () => {}}
    />,
  );
}

it("offers the release tour once on library launch without covering deep links", () => {
  const saved = new Map<string, string>();
  vi.stubGlobal("localStorage", { getItem: saved.get.bind(saved), setItem: saved.set.bind(saved) });
  expect(shouldStartGuide("library", false)).toBe(false);
  for (const page of ["stage", "settings", "studio"] as const) {
    expect(shouldStartGuide(page, true)).toBe(false);
  }
  expect(shouldStartGuide("library", true)).toBe(true);
  rememberGuide();
  expect(shouldStartGuide("library", true)).toBe(false);
});

it("opens song creation for an empty library and prioritizes search for returning singers", () => {
  const empty = renderLibrary([]);
  expect(empty).toContain("上传本地音视频");
  expect(empty).toMatch(/<button[^>]*data-guide="add"[^>]*>/);
  expect(empty).not.toContain('id="library-create" hidden');
  expect(empty).not.toContain("搜索歌名或歌手");

  const ready = renderLibrary([song]);
  expect(ready).toMatch(/<button[^>]*data-guide="add"[^>]*aria-controls="library-create" aria-expanded="false"/);
  expect(ready).toContain('id="library-create" hidden');
  expect(ready).toContain('aria-label="搜索歌名或歌手"');
  expect(ready).toContain("去欢唱");
});

it("combines singer and title keywords with lyric-only and export filters", () => {
  const pending = { ...song, todo: { "lyrics-review": 1 } };
  const other = { ...song, id: "other", todo: { "harmony-review": 1 }, readiness: ["待复核"] };
  const output = { ...song, id: "output", kind: "video" as const, project_id: other.id };
  const assets = [pending, other, output];
  const query = "  小夏  ＬＩＶＥ 星空 ";
  expect(matchesSong(song, query)).toBe(true);
  expect(matchesSong(song, "小夏 夏夜")).toBe(false);
  expect(matchesSong({ ...song, song: "夏夜" }, "小夏 夏夜")).toBe(true);

  const todo = renderLibrary(assets, { query, filter: "todo" });
  expect(todo).toContain('id="asset-song"');
  expect(todo).not.toContain('id="asset-other"');
  expect(todo).toContain('aria-label="清除搜索"');
  const exported = renderLibrary(assets, { filter: "exports" });
  expect(exported).toContain('id="asset-other"');
  expect(exported).not.toContain('id="asset-song"');
  expect(exported).not.toContain('id="asset-output"');
});

it("distinguishes going to the room from adding a duplicate and prevents playing missing assets", () => {
  const queue: SingingQueue = {
    version: 1, revision: "one", migrated: true,
    entries: [{ id: "entry", asset_id: song.id, key: 0, rate: 1, singer: "", gains: {}, available: true, status: "current" }],
  };
  const html = renderLibrary([song], {}, queue);
  expect(html).toContain("正在演唱");
  expect(html).toContain("进房");
  expect(html).toContain("再点");
  expect(isPlayable({ ...song, kind: "bundle" })).toBe(false);
  const missing = renderLibrary([{ ...song, readiness: ["媒体不可用"] }]);
  expect(missing).toContain("媒体不可用");
  expect(missing).not.toContain("去欢唱");
  expect(missing).not.toContain("点歌");
});

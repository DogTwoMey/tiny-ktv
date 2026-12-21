import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { expect, it } from "vitest";
import { creationDefaults, isCompleteSource, mergeCreationDefaults, smartLyricsSource } from "./features/library/creation";
import { describeAssetCard } from "./features/library/LibraryView";
import QuickCreateCard from "./features/library/QuickCreateCard";
import { jobDestination, jobTitle, visibleJobs } from "./jobs";
import { defaults, hasAvailableSource, type Asset, type Job, type StudioCapabilities } from "./types";
import { libraryView, nextReviewIndex, parseRoute, rememberSong, rememberView, songView, sortLibrary } from "./workspace";

it("keeps user choices while adapting creation defaults to capabilities", () => {
  const current = creationDefaults(defaults);
  const updated = creationDefaults({ ...defaults, default_mode: "none", lyrics_source: "import", language: "ja" });
  expect(mergeCreationDefaults(current, updated, new Set<keyof typeof current>(["lyrics"]))).toEqual({
    ...updated,
    lyrics: current.lyrics,
  });
  expect(smartLyricsSource("online", { bilibili: true, dlna: false, online_lyrics: false })).toBe("online");
  expect(smartLyricsSource("transcribe", { bilibili: true, dlna: false, ai: { transcription: false } })).toBe("import");
  expect(isCompleteSource("BV1Yq4y1h77V")).toBe(true);
  expect(isCompleteSource("https://b23.tv/example")).toBe(true);
  expect(isCompleteSource("https://media.example.org/watch/song-42")).toBe(true);
  expect(isCompleteSource("https://media.example.org/")).toBe(false);
  expect(isCompleteSource("BV1Yq4")).toBe(false);
});

function renderCreateCard(capabilities: StudioCapabilities) {
  return renderToStaticMarkup(
    createElement(QuickCreateCard, {
      settings: defaults,
      capabilities,
      onJob: () => {},
      preflight: async () => true,
      onOpenSettings: () => {},
    }),
  );
}

it("recognizes YouTube links in the shared video field", () => {
  expect(isCompleteSource("https://www.youtube.com/watch?v=abcdefghijk")).toBe(true);
  expect(isCompleteSource("分享视频：https://youtu.be/abcdefghijk?si=abc")).toBe(true);
  expect(isCompleteSource("https://www.youtube.com/shorts/abcdefghijk")).toBe(true);
});

it("offers one input for available video sources and keeps local upload accessible", () => {
  const bilibili = {
    id: "downkyi",
    name: "哔哩哔哩",
    platform: "bilibili",
    available: true,
    placeholder: "粘贴哔哩哔哩视频链接、分享文案或 BV 号…",
  };
  const youtube = {
    id: "youtube",
    name: "YouTube",
    platform: "youtube",
    available: true,
    placeholder: "粘贴 YouTube 视频链接…",
  };
  const videoInput = /<input[^>]*aria-label="在线视频链接"[^>]*>/g;
  const both = renderCreateCard({ dlna: false, sources: [bilibili, youtube] });
  expect(both).toContain("在线来源：哔哩哔哩、YouTube");
  expect(both.match(videoInput)).toHaveLength(1);
  expect(both).toContain('placeholder="粘贴在线视频链接或分享文案…"');
  expect(both).toContain("上传本地音视频");

  const noBili = { ...bilibili, available: false, unavailable_reason: "Downkyi 组件不可用" };
  const noYoutube = { ...youtube, available: false, unavailable_reason: "YouTube 组件不可用" };
  const youtubeOnly = renderCreateCard({ dlna: false, bilibili: false, sources: [noBili, youtube] });
  expect(youtubeOnly).toContain(youtube.placeholder);
  expect(youtubeOnly.match(videoInput)?.[0]).not.toContain(" disabled=");
  expect(renderCreateCard({ dlna: false, sources: [bilibili, noYoutube] })).toContain(bilibili.placeholder);

  const offline = renderCreateCard({ dlna: false, sources: [noBili, noYoutube] });
  expect(offline.match(videoInput)?.[0]).toContain(" disabled=");
  expect(offline).toContain(noBili.unavailable_reason);
  expect(offline).toContain(noYoutube.unavailable_reason);
  expect(offline).toContain("上传本地音视频");
});

it("degrades cleanly when Downkyi is unavailable and adapts dynamically to replacement source providers", () => {
  const offlineCaps: StudioCapabilities = {
    bilibili: false,
    dlna: false,
    sources: [
      {
        id: "downkyi",
        name: "哔哩哔哩",
        platform: "bilibili",
        available: false,
        unavailable_reason: "Downkyi 桥接程序缺失",
      },
    ],
  };
  expect(hasAvailableSource({ dlna: false, bilibili: true })).toBe(true);
  expect(hasAvailableSource({ dlna: false, bilibili: true, sources: [] })).toBe(false);
  expect(hasAvailableSource(offlineCaps)).toBe(false);
  const offlineHtml = renderCreateCard(offlineCaps);
  expect(offlineHtml).toContain("Downkyi 桥接程序缺失");
  expect(offlineHtml).toContain("选择本地音频或视频文件");
  expect(offlineHtml).toContain("一键生成 16 秒离线示例曲");

  const replacedCaps: StudioCapabilities = {
    bilibili: false,
    dlna: false,
    sources: [
      {
        id: "downkyi",
        name: "哔哩哔哩",
        platform: "bilibili",
        available: false,
      },
      {
        id: "ytdlp",
        name: "通用视频源 (yt-dlp)",
        platform: "generic",
        available: true,
        placeholder: "粘贴任意视频网页链接，或拖拽本地音视频",
      },
    ],
  };
  expect(hasAvailableSource(replacedCaps)).toBe(true);
  const replacedHtml = renderCreateCard(replacedCaps);
  expect(replacedHtml).toContain("粘贴任意视频网页链接，或拖拽本地音视频");
  expect(replacedHtml).not.toContain("Downkyi 桥接程序缺失");
});

it("separates lyric and harmony views while sharing playback time", () => {
  rememberSong("view-test", { time: 12 });
  rememberView("view-test", "lyrics", { selectedTime: 5, zoom: 2 });
  rememberView("view-test", "harmony", { selectedTime: 8, zoom: 4 });
  expect(songView("view-test", "lyrics")).toMatchObject({ time: 12, selectedTime: 5, zoom: 2 });
  expect(songView("view-test", "harmony")).toMatchObject({ time: 12, selectedTime: 8, zoom: 4 });
  expect(libraryView({ query: "hello", filter: "unknown", scroll: -10 })).toMatchObject({
    query: "hello",
    filter: "all",
    scroll: 0,
  });
  expect(parseRoute({ page: "studio", assetId: "song", task: "lyrics-review" })?.task).toBe("lyrics-review");
  expect(parseRoute({ page: "library", task: "private" })).toBeUndefined();
});

it("sorts library songs by visit, edit, addition and total unfinished work", () => {
  const first: Asset = { id: "sort-a", kind: "project", title: "A", created_at: 1, edited_at: 5, todo: { import: 1 } };
  const second: Asset = {
    ...first, id: "sort-b", title: "B", created_at: 2, edited_at: 2, todo: { align: 1, "lyrics-review": 2 },
  };
  const third: Asset = { id: "sort-c", kind: "audio", title: "C", created_at: 3 };
  const songs = [first, second, third];
  rememberSong(second.id, { openedAt: 6000 });
  expect(sortLibrary(songs, libraryView(undefined).sort)).toEqual([second, third, first]);
  expect(sortLibrary(songs, "edited")).toEqual([first, third, second]);
  expect(sortLibrary(songs, "addedDesc")).toEqual([third, second, first]);
  expect(sortLibrary(songs, "addedAsc")).toEqual([first, second, third]);
  expect(sortLibrary(songs, "todoAsc")).toEqual([third, first, second]);
  expect(sortLibrary(songs, libraryView({ sort: "todoDesc" }).sort)).toEqual([second, first, third]);
  expect(songs).toEqual([first, second, third]);
});

it("routes generated outputs to their Song Studio tab and retains every retryable failure", () => {
  const asset: Asset = { id: "song", title: "Song", kind: "project", created_at: 1 };
  const output: Job = {
    id: "job",
    title: "Job",
    operation: "produce",
    asset_id: "output",
    source_asset_id: "song",
    status: "completed",
    stage: "",
    created_at: 1,
  };
  expect(jobDestination(output, [asset])?.route).toEqual({ page: "studio", assetId: "song", tab: "mix", task: "output" });
  expect(jobDestination({ ...output, operation: "harmony" }, [asset])?.route).toEqual({
    page: "studio",
    assetId: "song",
    tab: "harmony",
  });
  expect(jobDestination({ ...output, operation: "harmony" }, [asset])?.label).toBe("打开和弦谱面");
  expect(jobDestination({ ...output, operation: "practice_pitch" }, [asset])?.route).toEqual({
    page: "studio",
    assetId: "song",
    tab: "mix",
  });
  expect(jobTitle({ ...output, operation: "import", asset_id: "song" }, [asset])).toBe("Song");
  const failures = Array.from({ length: 15 }, (_, i) => ({
    ...output,
    id: String(i),
    status: "failed" as const,
    retryable: true,
  }));
  expect(visibleJobs([...failures, output])).toHaveLength(16);
});

it("advances review through remaining items and stops after the last confirmation", () => {
  expect(nextReviewIndex([{ reviewed: true }, {}, {}], 0)).toBe(1);
  expect(nextReviewIndex([{}, { reviewed: true }], 1)).toBe(0);
  expect(nextReviewIndex([{ reviewed: true }, { reviewed: true }], 1)).toBe(-1);
  expect(nextReviewIndex([], 0)).toBe(-1);
});

it("summarizes compact song cards with tuning, stem breakdown, musical key, and lyric progress", () => {
  const richSong: Asset = {
    id: "karma",
    title: "FUZI × MAAS - Circle of Karma",
    kind: "project",
    created_at: 1,
    duration: 266,
    language: "en",
    artist: "FUZI × MAAS",
    cue_count: 59,
    word_timed_count: 59,
    reviewed_count: 59,
    has_stems: true,
    stem_kinds: ["instrumental", "harmony", "male", "female"],
    singer_count: 3,
    has_harmony: true,
    musical_key: "Cm",
    mix_key: -3,
    mix_tempo: 0.95,
  };
  const summary = describeAssetCard(richSong, 2);
  expect(summary.metaItems).toEqual(["英语", "4:26"]);
  expect(summary.tuningItems).toEqual(["-3 半音", "0.95×"]);
  expect(summary.badges.map((b) => b.label)).toEqual([
    "男女声分轨 · 3角色 + 和声",
    "59 句逐字 · 已校完",
    "Cm 调 · 和弦谱",
    "2 个成片",
  ]);

  const unalignedSong: Asset = {
    id: "todo",
    title: "布虎记",
    kind: "project",
    created_at: 2,
    duration: 268,
    language: "zh",
    artist: "洛天依",
    cue_count: 55,
    has_stems: false,
    todo: { align: 4, "lyrics-review": 12 },
  };
  const pendingSummary = describeAssetCard(unalignedSong, 0);
  expect(pendingSummary.metaItems).toEqual(["洛天依", "中文", "4:28"]);
  expect(pendingSummary.badges).toEqual([
    { label: "原声媒体", tone: "muted" },
    { label: "55 句 · 4 待对齐", tone: "warning" },
  ]);
});

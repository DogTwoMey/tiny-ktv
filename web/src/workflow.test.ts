import { expect, it } from "vitest";
import { creationDefaults, isCompleteSource, mergeCreationDefaults, smartLyricsSource } from "./creation";
import { jobDestination, jobTitle, visibleJobs } from "./jobs";
import { libraryView, nextReviewIndex, parseRoute, rememberSong, rememberView, songView } from "./workspace";
import { defaults, type Asset, type Job } from "./types";

it("keeps user choices while adapting creation defaults to capabilities", () => {
  const current = creationDefaults(defaults);
  const updated = creationDefaults({ ...defaults, default_mode: "none", lyrics_source: "import", language: "ja" });
  expect(mergeCreationDefaults(current, updated, new Set<keyof typeof current>(["lyrics"]))).toEqual({
    ...updated,
    lyrics: current.lyrics,
  });
  expect(smartLyricsSource("online", { bilibili: true, dlna: false, online_lyrics: false })).toBe("transcribe");
  expect(smartLyricsSource("transcribe", { bilibili: true, dlna: false, ai: { transcription: false } })).toBe("import");
  expect(isCompleteSource("BV1Yq4y1h77V")).toBe(true);
  expect(isCompleteSource("https://b23.tv/example")).toBe(true);
  expect(isCompleteSource("BV1Yq4")).toBe(false);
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
  expect(jobDestination(output, [asset])?.route).toEqual({ page: "studio", assetId: "song", tab: "export" });
  expect(jobDestination({ ...output, operation: "harmony" }, [asset])?.label).toBe("打开练唱与和弦");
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

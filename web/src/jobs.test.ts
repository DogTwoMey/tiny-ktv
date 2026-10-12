import { expect, it } from "vitest";
import { activeEditorJob, visibleJobs, libraryProjects, projectAsset, processingJobs, jobDestination } from "./jobs";
import type { Asset, Job } from "./types";

it("groups outputs by project ID and keeps same-title projects separate", () => {
  const project: Asset = { id: "one", kind: "project", title: "Song", created_at: 1 };
  const other: Asset = { ...project, id: "two" };
  const output: Asset = { ...project, id: "output", kind: "video", project_id: "one" };
  const standalone: Asset = { ...output, id: "standalone", project_id: "standalone" };
  const assets = [output, other, project, standalone];
  expect(libraryProjects(assets)).toEqual([other, project, standalone]);
  expect(projectAsset(output, assets)).toBe(project);
  const job: Job = { id: "job", title: "Song", project_id: "one", asset_id: "output", operation: "export", created_at: 1, status: "running", stage: "" };
  expect(activeEditorJob([job], "one")).toBe(job);
  expect(activeEditorJob([job], "two")).toBeUndefined();
  expect(jobDestination(job, assets)?.route).toEqual({ page: "library", assetId: "one", tab: "mix" });
  expect(processingJobs([job, { ...job, id: "done", status: "completed" }, { ...job, id: "failed", status: "failed" }, { ...job, id: "harmony", operation: "harmony" }])).toEqual([job]);
});

it("keeps the running job and all queued jobs beyond the history limit", () => {
  const history: Job[] = Array.from({ length: 15 }, (_, index) => ({
    id: `done-${index}`,
    title: "Finished",
    status: "completed",
    stage: "",
    created_at: 100 - index,
  }));
  const queued: Job[] = Array.from({ length: 14 }, (_, index) => ({
    id: `queued-${index}`,
    title: "Queued",
    status: "queued",
    stage: "",
    created_at: 80 - index,
  }));
  const running: Job = {
    id: "old-running",
    title: "Running",
    status: "running",
    stage: "",
    created_at: 1,
  };
  const result = visibleJobs([...history, ...queued, running]);
  expect(result.slice(0, 15)).toEqual([...queued, running]);
  expect(result.slice(15)).toEqual(history.slice(0, 12));
  expect(new Set(result.map((job) => job.id)).size).toBe(result.length);
});

it("shows one finished row per project and normalizes older lyric-review jobs", () => {
  const jobs: Job[] = [
    { id: "harmony", title: "歌曲和声", status: "review", stage: "等待歌词审核", created_at: 3, asset_id: "song" },
    { id: "align", title: "歌曲对齐", status: "review", stage: "等待歌词审核", created_at: 2, asset_id: "song" },
    { id: "create", title: "歌曲", status: "review", stage: "等待歌词审核", created_at: 1, asset_id: "song" },
  ];
  expect(visibleJobs(jobs)).toEqual([{ ...jobs[0], status: "completed", stage: "工程已就绪" }]);
});

it("locks only the project with a queued or running job and releases it on completion", () => {
  const queued: Job = { id: "align", title: "歌曲 · 歌词对齐", operation: "align", status: "queued", stage: "等待处理", created_at: 3, asset_id: "song" };
  const unrelated: Job = { id: "other", title: "其他任务", operation: "singers", status: "running", stage: "处理中", created_at: 2, asset_id: "other-song" };
  expect(activeEditorJob([queued, unrelated], "song")).toBe(queued);
  expect(activeEditorJob([{ ...queued, status: "running" }, unrelated], "song")?.operation).toBe("align");
  expect(activeEditorJob([{ ...queued, status: "completed" }, unrelated], "song")).toBeUndefined();
  expect(activeEditorJob([{ ...queued, status: "failed" }, unrelated], "song")).toBeUndefined();
  expect(activeEditorJob([unrelated], "song")).toBeUndefined();
});

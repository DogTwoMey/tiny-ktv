import { expect, it } from "vitest";
import {
  activeEditorJob,
  describeCompletedEditorJob,
  visibleJobs,
  libraryProjects,
  projectAsset,
  processingJobs,
  jobDestination,
} from "./jobs";
import type { Asset, Job, Project } from "./types";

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
  expect(jobDestination(job, assets)?.route).toEqual({ page: "studio", assetId: "one", tab: "mix", task: "output" });
  expect(processingJobs([job, { ...job, id: "done", status: "completed" }, { ...job, id: "failed", status: "failed" }])).toEqual([job]);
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

it("summarizes terminal singer and alignment jobs truthfully from reloaded project state", () => {
  const baseProject: Project = {
    version: 3,
    title: "布虎记",
    language: "zh",
    video: "video.mp4",
    audio: "audio.wav",
    duration: 268,
    key: 0,
    cues: [
      { start: 10, end: 14, tokens: [{ text: "第一句", ruby: "" }], reviewed: true },
      { start: 15, end: 19, tokens: [{ text: "第二句", ruby: "" }], reviewed: true },
    ],
  };
  const singerJob: Job = {
    id: "s1",
    title: "布虎记 · 演唱者识别",
    operation: "singers",
    status: "completed",
    stage: "完成",
    created_at: 10,
    asset_id: "song",
  };

  expect(describeCompletedEditorJob(singerJob, {
    ...baseProject, singer_analysis: { assigned: 2, unmatched: 1 },
  }).text).toContain("1 句尚未确定歌手");

  expect(
    describeCompletedEditorJob(singerJob, {
      ...baseProject,
      singers: { "female-1": { display_name: "女声 1" }, "female-2": { display_name: "女声 2" } },
      singer_analysis: { assigned: 2, uncertain: 0 },
    }),
  ).toEqual({
    text: "演唱者角色识别已完成：已自动着色 2 句歌词（共 2 个角色）。",
    severity: "success",
  });

  expect(
    describeCompletedEditorJob(singerJob, {
      ...baseProject,
      cues: baseProject.cues.map((c) => ({ ...c, alignment: { estimated: true } })),
      singer_analysis: { assigned: 0, uncertain: 0 },
    }),
  ).toEqual({
    text: "当前歌词尚未对齐时间轴（仍为预估时间），请先执行「AI 自动打轴」后再识别演唱角色。",
    severity: "warning",
  });

  expect(
    describeCompletedEditorJob(
      { ...singerJob, id: "a1", operation: "align", title: "布虎记 · 歌词对齐" },
      {
        ...baseProject,
        cues: [baseProject.cues[0], { ...baseProject.cues[1], alignment: { estimated: true } }],
      },
    ),
  ).toEqual({
    text: "AI 歌词打轴已完成。全曲仍有 1 句时间轴待核对。",
    severity: "warning",
  });

  const job = { ...singerJob, operation: "align" };
  const indices = [2, 8, 13, 41, 50];
  const affected = { ...baseProject,
    alignment: { regions: indices.map((i) => ({ indices: [i] })) },
    cues: Array.from({ length: 64 }, (_, i) => ({
      ...baseProject.cues[0], alignment: indices.includes(i) ? { word_detail: "unavailable" } : undefined,
    })),
  };
  expect(describeCompletedEditorJob(job, affected)).toEqual({
    text: "AI 歌词打轴已完成，本次处理 5 句。全曲仍有 5 句时间轴待核对，其中 5 句逐字待校。",
    severity: "warning",
  });
  expect(describeCompletedEditorJob(job, {
    ...affected, cues: affected.cues.map((c) => ({ ...c, alignment: undefined })),
  })).toEqual({ text: "AI 歌词打轴已完成，本次处理 5 句。", severity: "success" });
});

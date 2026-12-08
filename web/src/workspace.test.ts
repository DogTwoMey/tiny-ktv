import { describe, expect, it } from "vitest";
import { parseRoute, projectEdits } from "./workspace";
import type { Project } from "./types";

describe("workspace navigation & edit boundaries", () => {
  it("keeps media and model evidence out of edit requests", () => {
    const project: Project = {
      version: 1,
      title: "song",
      language: "zh",
      video: "v.mp4",
      audio: "a.wav",
      duration: 20,
      key: 0,
      cues: [],
      revision: "r",
      harmony: { analysis: { duration: 20, segments: [] } },
    };
    expect(projectEdits(project)).toEqual({ title: "song", language: "zh", cues: [], revision: "r" });
  });

  it("maps legacy routes onto 3-tab Studio layout and rejects invalid navigation fields", () => {
    expect(parseRoute({ page: "create" })).toEqual({ page: "library" });
    expect(parseRoute({ page: "harmony", assetId: "a1" })).toEqual({ page: "studio", assetId: "a1", tab: "harmony" });
    expect(parseRoute({ page: "studio", assetId: "a1", tab: "practice" })).toEqual({
      page: "studio",
      assetId: "a1",
      tab: "mix",
    });
    expect(parseRoute({ page: "studio", assetId: "a1", tab: "practice", task: "harmony-review" })).toEqual({
      page: "studio",
      assetId: "a1",
      tab: "harmony",
      task: "harmony-review",
    });
    expect(parseRoute({ page: "library", assetId: "a1", tab: "mix", token: "private" })).toEqual({
      page: "studio",
      assetId: "a1",
      tab: "mix",
    });
    expect(parseRoute({ page: "studio", assetId: "a1", tab: "export" })).toEqual({
      page: "studio",
      assetId: "a1",
      tab: "mix",
      task: "output",
    });
    expect(parseRoute({ page: "library", assetId: "../private" })).toBeUndefined();
    expect(parseRoute({ page: "unknown" })).toBeUndefined();
  });
});

import { describe, expect, it } from "vitest";
import { draftMatches, parseRoute, projectEdits } from "./workspace";
import type { Project } from "./types";

describe("workspace recovery boundaries", () => {
  it("keeps media and model evidence out of edit requests", () => {
    const project: Project = { version: 1, title: "song", language: "zh", video: "v.mp4", audio: "a.wav", duration: 20, key: 0, cues: [], revision: "r", harmony: { secret: "evidence" } };
    expect(projectEdits(project)).toEqual({ title: "song", language: "zh", cues: [], revision: "r" });
  });
  it("requires all draft bindings to match before restoration", () => {
    const draft = { revision: "r", fingerprint: "a", model: "structured", value: {}, savedAt: 1 };
    expect(draftMatches(draft, "r", "a", "structured")).toBe(true);
    expect(draftMatches(draft, "r2", "a", "structured")).toBe(false);
    expect(draftMatches(draft, "r", "b", "structured")).toBe(false);
    expect(draftMatches(draft, "r", "a", "spectral")).toBe(false);
  });
  it("restores only validated navigation fields", () => {
    expect(parseRoute({ page: "library", assetId: "a1", tab: "mix", token: "private" })).toEqual({ page: "library", assetId: "a1", tab: "mix" });
    expect(parseRoute({ page: "library", assetId: "../private" })).toBeUndefined();
    expect(parseRoute({ page: "unknown" })).toBeUndefined();
  });
});

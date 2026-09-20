import { expect, it } from "vitest";
import { visibleJobs } from "./jobs";
import type { Job } from "./types";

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

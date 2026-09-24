import type { Job } from "./types";

// Find the running task that currently locks edits to this project.
export function activeEditorJob(jobs: Job[], assetId: string): Job | undefined {
  return jobs.find(job => job.asset_id === assetId && (job.status === "queued" || job.status === "running"));
}

// Keep every cancellable job visible alongside the newest completed history.
export function visibleJobs(jobs: Job[]): Job[] {
  const active = (job: Job) =>
    job.status === "queued" || job.status === "running";
  const seen = new Set<string>();
  const history = jobs.filter((job) => !active(job)).filter((job) => {
    if (!job.asset_id) return true;
    if (seen.has(job.asset_id)) return false;
    seen.add(job.asset_id);
    return true;
  }).slice(0, 12).map((job) => job.status === "review"
    ? { ...job, status: "completed" as const, stage: "工程已就绪" } : job);
  return [
    ...jobs.filter(active),
    ...history,
  ];
}

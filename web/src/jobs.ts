import type { Job } from "./types";

// Keep every cancellable job visible alongside the newest completed history.
export function visibleJobs(jobs: Job[]): Job[] {
  const active = (job: Job) =>
    job.status === "queued" || job.status === "running";
  return [
    ...jobs.filter(active),
    ...jobs.filter((job) => !active(job)).slice(0, 12),
  ];
}

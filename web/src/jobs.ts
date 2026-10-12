import type { Asset, Job } from "./types";
import type { WorkspaceRoute } from "./workspace";

export function jobTitle(job: Job, assets: Asset[]) {
  return job.operation === "import" ? assets.find(asset => asset.id === job.asset_id)?.title || "工程包导入" : job.title || "新建创作任务";
}

export function jobDestination(job: Job, assets: Asset[]): { label: string; route: WorkspaceRoute } | undefined {
  const source = assets.find(asset => asset.id === (job.project_id || job.source_asset_id || job.asset_id)) || assets.find(asset => asset.id === job.asset_id);
  if (!source) return undefined;
  const operation = job.operation || "";
  if (operation.startsWith("harmony")) return { label: "查看和声", route: { page: "harmony", assetId: source.id } };
  if (source.kind === "project") {
    if (operation.startsWith("practice_")) return { label: "继续练习", route: { page: "library", assetId: source.id, tab: "practice" } };
    if (["produce", "preview_mix", "separate", "stem", "export"].includes(operation)) return { label: "继续混音", route: { page: "library", assetId: source.id, tab: "mix" } };
    return { label: "查看歌词", route: { page: "library", assetId: source.id, tab: "lyrics" } };
  }
  return { label: source.kind === "bundle" ? "返回曲库" : "查看作品", route: { page: "library", assetId: source.id } };
}

// Find the running task that currently locks edits to this project.
export function activeEditorJob(jobs: Job[], assetId: string): Job | undefined {
  return jobs.find(job => (job.project_id || job.source_asset_id || job.asset_id) === assetId && (job.status === "queued" || job.status === "running"));
}

export function projectAsset(asset: Asset, assets: Asset[]): Asset {
  const seen = new Set<string>();
  while (asset.kind !== "project" && !seen.has(asset.id)) {
    seen.add(asset.id);
    const source = assets.find(item => item.id === (asset.project_id || asset.source_asset_id));
    if (!source) break;
    asset = source;
  }
  return asset;
}

export function libraryProjects(assets: Asset[]): Asset[] {
  return assets.filter(asset => projectAsset(asset, assets).id === asset.id);
}

export function processingJobs(jobs: Job[]): Job[] {
  return jobs.filter(job => ["queued", "running"].includes(job.status) && ["generate", "lyrics", "align", "singers", "separate", "stem", "produce", "preview_mix", "export", "workspace"].includes(job.operation || ""));
}

// Keep every cancellable job visible alongside the newest completed history.
export function visibleJobs(jobs: Job[]): Job[] {
  const active = (job: Job) =>
    job.status === "queued" || job.status === "running";
  const seen = new Set<string>();
  const history = jobs.filter((job) => !active(job)).filter((job) => {
    if (job.retryable && ["failed", "cancelled"].includes(job.status)) return false;
    if (!job.asset_id) return true;
    const key = `${job.asset_id}:${job.operation || ""}`;
    if (seen.has(key)) return false;
    seen.add(key);
    return true;
  }).slice(0, 12).map((job) => job.status === "review"
    ? { ...job, status: "completed" as const, stage: "工程已就绪" } : job);
  return [
    ...jobs.filter(active),
    ...jobs.filter(job => job.retryable && ["failed", "cancelled"].includes(job.status)),
    ...history,
  ];
}

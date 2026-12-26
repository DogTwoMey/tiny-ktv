import { alignmentHighlight, isHarmonyCue, needsTimingReview } from "./lyrics";
import type { Asset, Job, Project } from "./types";
import type { WorkspaceRoute } from "./workspace";

export function jobTitle(job: Job, assets: Asset[]) {
  return job.operation === "import"
    ? assets.find((asset) => asset.id === job.asset_id)?.title || "工程包导入"
    : job.title || "歌曲处理任务";
}

export function jobDestination(job: Job, assets: Asset[]): { label: string; route: WorkspaceRoute } | undefined {
  const source =
    assets.find((asset) => asset.id === (job.project_id || job.source_asset_id || job.asset_id)) ||
    assets.find((asset) => asset.id === job.asset_id);
  if (!source) return undefined;
  const project = projectAsset(source, assets);
  const operation = job.operation || "";
  if (operation.startsWith("harmony")) {
    return { label: "打开和弦谱面", route: { page: "studio", assetId: project.id, tab: "harmony" } };
  }
  if (["produce", "export"].includes(operation)) {
    return { label: "查看导出结果", route: { page: "studio", assetId: project.id, tab: "mix", task: "output" } };
  }
  if (operation.startsWith("practice_") || ["preview_mix", "separate", "stem"].includes(operation)) {
    return { label: "打开伴奏与混音", route: { page: "studio", assetId: project.id, tab: "mix" } };
  }
  if (project.kind === "project") {
    return { label: "进入工作台", route: { page: "studio", assetId: project.id, tab: "lyrics" } };
  }
  return { label: "返回曲库", route: { page: "library" } };
}

export function activeEditorJob(jobs: Job[], assetId: string): Job | undefined {
  return jobs.find(
    (job) =>
      (job.project_id || job.source_asset_id || job.asset_id) === assetId &&
      (job.status === "queued" || job.status === "running"),
  );
}

// Summarize concrete completion feedback once an editor background job finishes and project data reloads.
export function describeCompletedEditorJob(
  job: Job,
  project: Project,
): { text: string; severity: "success" | "info" | "warning" } {
  if (job.operation === "singers") {
    const assigned = typeof project.singer_analysis?.assigned === "number" ? project.singer_analysis.assigned : 0;
    const roleCount = Object.keys(project.singers || {}).length;
    const hasTimed = project.cues.some((c) => !isHarmonyCue(c) && !c.alignment?.estimated && c.end > c.start);
    if (job.title.includes("参考身份匹配") && project.singer_identity) {
      return { text: "参考声纹匹配已完成，角色结果已同步。", severity: "success" };
    }
    const unmatched = project.singer_analysis?.unmatched ?? 0;
    if (unmatched > 0) {
      return { text: "有 " + unmatched + " 句尚未确定歌手。请试听这些句子，标注独唱或合唱后可重新识别。", severity: "info" };
    }
    if (assigned > 0) {
      return {
        text: `演唱者角色识别已完成：已自动着色 ${assigned} 句歌词${roleCount > 0 ? `（共 ${roleCount} 个角色）` : ""}。`,
        severity: "success",
      };
    }
    if (!hasTimed) {
      return {
        text: "当前歌词尚未对齐时间轴（仍为预估时间），请先执行「AI 自动打轴」后再识别演唱角色。",
        severity: "warning",
      };
    }
    return {
      text: "已完成演唱者分析，但各句声部能量接近，未自动改写角色（可手动指定）。",
      severity: "info",
    };
  }
  if (job.operation === "align") {
    if (job.word_timing_index !== undefined) {
      return { text: `第 ${job.word_timing_index + 1} 句逐字打点已完成，起止时间已保留。可试听并微调色块。`, severity: "success" };
    }
    const regions = project.alignment?.regions;
    const indices = Array.isArray(regions) && regions.every((r) => Array.isArray(r?.indices))
      ? regions.flatMap((r) => r.indices) : [];
    const processed = indices.every((i) => Number.isInteger(i) && project.cues[i]) ? new Set(indices).size : 0;
    const scope = processed ? `，本次处理 ${processed} 句` : "";
    const remaining = project.cues.filter(needsTimingReview);
    const pendingWords = remaining.filter((c) => !alignmentHighlight(c)).length;
    const pending = remaining.length;
    const detail = pendingWords ? `，其中 ${pendingWords} 句逐字待校` : "";
    const review = pending ? `全曲仍有 ${pending} 句时间轴待核对${detail}。` : "";
    const recovered = project.alignment?.second_pass_repaired;
    const backing = project.alignment?.harmony_words_aligned;
    const extra = [
      typeof recovered === "number" && recovered > 0 ? `第二轮补打了 ${recovered} 句。` : "",
      typeof backing === "number" && backing > 0 ? `和声逐字打点完成 ${backing} 句。` : "",
    ].join("");
    return {
      text: `AI 歌词打轴已完成${scope}。${review}${extra}`,
      severity: pending ? "warning" : "success",
    };
  }
  return { text: `后台处理已完成：${job.title}`, severity: "success" };
}

export function projectAsset(asset: Asset, assets: Asset[]): Asset {
  const seen = new Set<string>();
  while (asset.kind !== "project" && !seen.has(asset.id)) {
    seen.add(asset.id);
    const source = assets.find((item) => item.id === (asset.project_id || asset.source_asset_id));
    if (!source) break;
    asset = source;
  }
  return asset;
}

export function libraryProjects(assets: Asset[]): Asset[] {
  return assets.filter((asset) => projectAsset(asset, assets).id === asset.id);
}

export function projectExports(projectId: string, assets: Asset[]): Asset[] {
  return assets.filter((item) => item.id !== projectId && projectAsset(item, assets).id === projectId);
}

export function processingJobs(jobs: Job[]): Job[] {
  return jobs.filter((job) => job.status === "queued" || job.status === "running");
}

export function visibleJobs(jobs: Job[]): Job[] {
  const active = (job: Job) => job.status === "queued" || job.status === "running";
  const seen = new Set<string>();
  const history = jobs
    .filter((job) => !active(job))
    .filter((job) => {
      if (job.retryable && ["failed", "cancelled"].includes(job.status)) return false;
      if (!job.asset_id) return true;
      const key = `${job.asset_id}:${job.operation || ""}`;
      if (seen.has(key)) return false;
      seen.add(key);
      return true;
    })
    .slice(0, 12)
    .map((job) => (job.status === "review" ? { ...job, status: "completed" as const, stage: "工程已就绪" } : job));
  return [
    ...jobs.filter(active),
    ...jobs.filter((job) => job.retryable && ["failed", "cancelled"].includes(job.status)),
    ...history,
  ];
}

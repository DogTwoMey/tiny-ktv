import { api, post } from "./api";
import type { SourceProviderInfo } from "./types";

export interface OperationRequest {
  id: string;
  model_id?: string;
}

export interface Blocker {
  code: string;
  model_id?: string;
  dependency?: string;
}

export interface Operation extends OperationRequest {
  available: boolean | null;
  blockers: Blocker[];
}

export interface OperationContext {
  label: string;
  assetId?: string;
  revision?: string;
  revisionPath?: "project" | "harmony";
  isCurrent?: () => boolean;
}

type ModelLookup = { check: "retry" | "align" | "align-words" | "gender" | "voices" | "references"; target: string };
export type Preflight = (input: OperationRequest[] | ModelLookup, context?: OperationContext) => Promise<boolean>;

export interface ModelItem {
  id: string;
  label: string;
  description: string;
  source: string;
  installed: boolean | null;
  verified?: boolean | null;
  bytes: number;
  expected_bytes: number;
  completed_bytes: number;
  partial_bytes: number;
  status: string;
  stage: string;
  error?: string;
  group?: string;
  runtime_ready?: boolean;
  download_available: boolean;
  noncommercial_accepted?: boolean;
  license_revision?: string;
  alignment_default?: boolean;
}

export interface CapabilitiesSnapshot {
  models: ModelItem[];
  model_bytes: number;
  active: string | null;
  dependencies: Record<string, boolean>;
  operations?: Operation[];
  requested_operations?: OperationRequest[];
  sources?: SourceProviderInfo[];
}

export function operationBlockers(operations: Operation[] | undefined, requests: OperationRequest[]): Blocker[] {
  return requests
    .flatMap((request) => {
      const operation = operations?.find((item) => item.id === request.id && item.model_id === request.model_id);
      if (!operation) return request.model_id ? [{ code: "unavailable", model_id: request.model_id }] : [];
      if (operation.available === null || operation.available === true) return [];
      return operation.blockers.length ? operation.blockers : [{ code: "unavailable", model_id: request.model_id }];
    })
    .filter(
      (blocker, index, all) =>
        all.findIndex(
          (item) =>
            item.code === blocker.code && item.model_id === blocker.model_id && item.dependency === blocker.dependency,
        ) === index,
    );
}

export const blockerLabels: Record<string, string> = {
  missing_dependency: "主机需要安装对应 AI 推理组件。",
  missing_weights: "所选模型权重尚未下载。",
  unverified_weights: "所选模型文件需要校验。",
  missing_model_runtime: "所选模型的独立运行环境需要准备。",
  not_integrated: "所选模型尚未接入此功能。",
  missing_media_runtime: "主机的 FFmpeg 媒体组件需要修复。",
  unavailable: "此功能暂不可用，请检查运行环境。",
};

export async function setHyperSyncConsent(model: ModelItem, noncommercial: boolean) {
  if (model.id !== "hypersync" || !model.license_revision) throw new Error("请刷新状态后重新确认 HyperSync 许可。");
  await post("/models/hypersync/consent", { noncommercial, revision: model.license_revision });
  if (noncommercial) await post("/models/hypersync/download");
}

export function modelPlan(snapshot: CapabilitiesSnapshot, requests: OperationRequest[]) {
  const hyperSync = snapshot.models.some((model) => model.id === "hypersync" && model.alignment_default);
  const requirements = requests.map((request) =>
    hyperSync && request.id === "align" && ["turbo", "small", "large-v3"].includes(request.model_id ?? "")
      ? { ...request, model_id: "hypersync" }
      : request,
  );
  const blockers = operationBlockers(snapshot.operations, requirements).filter((item) => item.code !== "unverified_weights");
  const models = snapshot.models.filter((model) =>
    model.download_available && (model.id !== "hypersync" || model.noncommercial_accepted === true) &&
    blockers.some((item) => item.code === "missing_weights" && item.model_id === model.id),
  );
  const active = snapshot.models.find((model) => model.id === snapshot.active);
  return { blockers, models, active, canDownload: models.length > 0 && models.length === blockers.length };
}

export type ModelPlan = ReturnType<typeof modelPlan>;

export async function prepareModels(
  requests: OperationRequest[],
  approved: ModelItem[],
  isCurrent: () => boolean,
  update: (plan: ModelPlan) => void,
) {
  const remaining = new Set(approved.map((model) => model.id));
  let waitingFor: string | undefined;
  while (isCurrent()) {
    const snapshot = await api<CapabilitiesSnapshot>("/capabilities");
    if (!isCurrent()) return false;
    const plan = modelPlan(snapshot, requests);
    if (plan.blockers.length || plan.active) update(plan);
    if (waitingFor && snapshot.active !== waitingFor) {
      const model = snapshot.models.find((item) => item.id === waitingFor);
      if (!model?.verified) {
        throw new Error(model?.error || (model?.status === "cancelled" ? "下载已暂停，可继续下载。" : "模型校验未完成，请重试。"));
      }
      waitingFor = undefined;
    }
    if (!plan.blockers.length && !waitingFor) return true;
    if (snapshot.active) {
      if (remaining.delete(snapshot.active)) waitingFor = snapshot.active;
      await new Promise((resolve) => setTimeout(resolve, 1000));
      continue;
    }
    if (!plan.canDownload || plan.models.some((item) => !remaining.has(item.id))) return false;
    waitingFor = plan.models[0].id;
    remaining.delete(waitingFor);
    await post(`/models/${encodeURIComponent(waitingFor)}/download`);
  }
  return false;
}

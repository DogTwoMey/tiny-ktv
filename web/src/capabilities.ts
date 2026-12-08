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

export type Preflight = (requests: OperationRequest[], context?: OperationContext) => Promise<boolean>;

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
}

export interface CapabilitiesSnapshot {
  models: ModelItem[];
  model_bytes: number;
  active: string | null;
  dependencies: Record<string, boolean>;
  operations?: Operation[];
  sources?: SourceProviderInfo[];
}

export function operationBlockers(operations: Operation[] | undefined, requests: OperationRequest[]): Blocker[] {
  return requests
    .flatMap((request) => {
      const operation = operations?.find((item) => item.id === request.id && item.model_id === request.model_id);
      if (!operation || operation.available === null || operation.available === true) return [];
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

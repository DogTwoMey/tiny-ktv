import { afterEach, describe, expect, it, vi } from "vitest";
import { modelPlan, operationBlockers, prepareModels, type CapabilitiesSnapshot } from "./capabilities";

describe("operation preparation", () => {
  it("checks the selected model and combines only its missing requirements", () => {
    const blockers = [{ code: "missing_dependency", dependency: "transcription" }];
    const operations = [
      { id: "transcribe", model_id: "small", available: true, blockers: [] },
      { id: "transcribe", model_id: "turbo", available: false, blockers },
      { id: "separate", model_id: "vocal", available: false, blockers },
    ];
    expect(operationBlockers(operations, [{ id: "transcribe", model_id: "small" }])).toEqual([]);
    expect(operationBlockers(operations, [{ id: "transcribe", model_id: "turbo" }, { id: "separate", model_id: "vocal" }])).toEqual(blockers);
    expect(operationBlockers(undefined, [{ id: "produce" }])).toEqual([]);
    expect(operationBlockers([], [{ id: "align", model_id: "small" }])).toEqual([{ code: "unavailable", model_id: "small" }]);
    expect(operationBlockers([{ id: "harmony", available: null, blockers: [] }], [{ id: "harmony" }])).toEqual([]);
    expect(operationBlockers([{ id: "produce", available: false, blockers: [] }], [{ id: "produce" }])).toEqual([{ code: "unavailable", model_id: undefined }]);
  });
});

describe("on-demand model preparation", () => {
  const requests = [{ id: "separate", model_id: "vocal" }, { id: "align", model_id: "small" }];
  function snapshot(missing: string[], active: string | null = null): CapabilitiesSnapshot {
    return {
      active, dependencies: {}, model_bytes: 0,
      models: ["vocal", "small", "turbo"].map((id) => ({
        id, label: id, source: "", description: "", bytes: 0, expected_bytes: 10, completed_bytes: 0, partial_bytes: 0,
        installed: !missing.includes(id), verified: !missing.includes(id), status: "", stage: "", download_available: true,
      })),
      operations: requests.map((request) => ({
        ...request, available: !missing.includes(request.model_id),
        blockers: missing.includes(request.model_id) ? [{ code: "missing_weights", model_id: request.model_id }] : [],
      })),
    };
  }

  afterEach(() => {
    vi.unstubAllGlobals();
    vi.useRealTimers();
  });

  it("selects only missing models used by this task and blocks download when dependencies are missing", () => {
    const caps = snapshot(["small", "turbo"]);
    expect(modelPlan(caps, requests).models.map((model) => model.id)).toEqual(["small"]);
    caps.operations![1].blockers.push({ code: "missing_dependency" });
    expect(modelPlan(caps, requests).canDownload).toBe(false);
  });

  it("downloads the approved models serially and continues after verification", async () => {
    vi.useFakeTimers();
    const first = snapshot(["vocal", "small"]);
    const fetcher = vi.fn()
      .mockResolvedValueOnce(Response.json(first))
      .mockResolvedValueOnce(Response.json({}, { status: 202 }))
      .mockResolvedValueOnce(Response.json(snapshot(["vocal", "small"], "vocal")))
      .mockResolvedValueOnce(Response.json(snapshot(["small"])))
      .mockResolvedValueOnce(Response.json({}, { status: 202 }))
      .mockResolvedValueOnce(Response.json(snapshot([])));
    vi.stubGlobal("fetch", fetcher);
    const result = prepareModels(requests, modelPlan(first, requests).models, () => true, vi.fn());
    await vi.runAllTimersAsync();
    expect(await result).toBe(true);
    expect(fetcher.mock.calls.filter(([, options]) => options.method === "POST").map(([url]) => url))
      .toEqual(["/api/models/vocal/download", "/api/models/small/download"]);
  });

  it("stops on cancellation, a changed selection, or a failed download", async () => {
    const first = snapshot(["vocal", "small"]);
    const fetcher = vi.fn()
      .mockResolvedValueOnce(Response.json(first))
      .mockResolvedValueOnce(Response.json(first))
      .mockResolvedValueOnce(Response.json({}, { status: 202 }))
      .mockResolvedValueOnce(Response.json(first));
    vi.stubGlobal("fetch", fetcher);
    const approved = modelPlan(first, requests).models;
    expect(await prepareModels(requests, approved, () => false, vi.fn())).toBe(false);
    expect(fetcher).not.toHaveBeenCalled();
    expect(await prepareModels(requests, approved.slice(0, 1), () => true, vi.fn())).toBe(false);
    await expect(prepareModels(requests, approved, () => true, vi.fn())).rejects.toThrow("校验未完成");
    expect(fetcher).toHaveBeenCalledTimes(4);
  });
});

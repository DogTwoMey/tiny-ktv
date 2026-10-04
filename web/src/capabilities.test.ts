import { describe, expect, it } from "vitest";
import { operationBlockers } from "./capabilities";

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
    expect(operationBlockers([{ id: "harmony", available: null, blockers: [] }], [{ id: "harmony" }])).toEqual([]);
    expect(operationBlockers([{ id: "produce", available: false, blockers: [] }], [{ id: "produce" }])).toEqual([{ code: "unavailable", model_id: undefined }]);
  });
});

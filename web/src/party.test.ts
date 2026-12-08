import { describe, expect, it } from "vitest";
import { moveQueuedEntry, nextEntry, pinEntry, previousEntry, reorderEntry, type SingingEntry } from "./party";

function entry(id: string, status: SingingEntry["status"], available = true): SingingEntry {
  return { id, asset_id: `asset-${id}`, singer: "", key: 0, rate: 1, gains: {}, status, available };
}

describe("party queue helpers", () => {
  it("pins a queued song to the top of the queued section", () => {
    const entries = [
      entry("h1", "completed"),
      entry("cur", "current"),
      entry("q1", "queued"),
      entry("q2", "queued"),
      entry("q3", "queued"),
    ];
    expect(pinEntry(entries, "q3")).toEqual(["h1", "cur", "q3", "q1", "q2"]);
    expect(pinEntry(entries, "q1")).toEqual(["h1", "cur", "q1", "q2", "q3"]);
  });

  it("moves a queued song up or down within queued entries only", () => {
    const entries = [
      entry("cur", "current"),
      entry("q1", "queued"),
      entry("p1", "pending"),
      entry("q2", "queued"),
      entry("q3", "queued"),
    ];
    expect(moveQueuedEntry(entries, "q1", -1)).toEqual(["cur", "q1", "p1", "q2", "q3"]);
    expect(moveQueuedEntry(entries, "q2", -1)).toEqual(["cur", "q2", "p1", "q1", "q3"]);
    expect(moveQueuedEntry(entries, "q2", 1)).toEqual(["cur", "q1", "p1", "q3", "q2"]);
  });

  it("reorders entries before or after a drop target", () => {
    const entries = [entry("cur", "current"), entry("q1", "queued"), entry("q2", "queued"), entry("q3", "queued")];
    expect(reorderEntry(entries, "q3", "q1", "before")).toEqual(["cur", "q3", "q1", "q2"]);
    expect(reorderEntry(entries, "q1", "q3", "after")).toEqual(["cur", "q2", "q3", "q1"]);
    expect(reorderEntry(entries, "q2", "q2", "before")).toEqual(["cur", "q1", "q2", "q3"]);
  });

  it("finds previous and next playable entries", () => {
    const entries = [
      entry("h1", "completed", true),
      entry("h2", "skipped", false),
      entry("cur", "current", true),
      entry("q1", "queued", false),
      entry("q2", "queued", true),
    ];
    expect(previousEntry(entries)?.id).toBe("h1");
    expect(nextEntry(entries)?.id).toBe("q2");
  });
});

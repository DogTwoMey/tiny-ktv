export interface SingingEntry {
  id: string;
  asset_id: string;
  singer: string;
  key: number;
  rate: number;
  gains: Record<string, number>;
  status: "pending" | "queued" | "preparing" | "current" | "completed" | "skipped" | "rejected";
  available: boolean;
  prepared_asset_id?: string;
  preparation_failed?: boolean;
}

export interface SingingQueue {
  version: 1;
  revision: string;
  migrated: boolean;
  entries: SingingEntry[];
}

export const singingStatus = {
  pending: "待审核",
  queued: "已排队",
  preparing: "准备演唱配方",
  current: "正在演唱",
  completed: "已完唱",
  skipped: "已跳过",
  rejected: "未接收",
};

// Generate a random idempotency token for queue commands.
export function newRequestId() {
  return Array.from(crypto.getRandomValues(new Uint8Array(16)), (value) => value.toString(16).padStart(2, "0")).join("");
}

// Move a queued entry up or down relative to adjacent queued entries.
export function moveQueuedEntry(entries: SingingEntry[], id: string, direction: -1 | 1) {
  const queuedIds = entries.filter((e) => e.status === "queued").map((e) => e.id);
  const queuedIndex = queuedIds.indexOf(id);
  const targetQueuedIndex = queuedIndex + direction;
  if (queuedIndex < 0 || targetQueuedIndex < 0 || targetQueuedIndex >= queuedIds.length) {
    return entries.map((e) => e.id);
  }
  const targetId = queuedIds[targetQueuedIndex];
  const order = entries.map((e) => e.id);
  const a = order.indexOf(id);
  const b = order.indexOf(targetId);
  [order[a], order[b]] = [order[b], order[a]];
  return order;
}

// Pin a queued entry to the first queued position (next up to sing).
export function pinEntry(entries: SingingEntry[], id: string) {
  const order = entries.map((e) => e.id);
  const fromIndex = order.indexOf(id);
  const firstQueuedIndex = entries.findIndex((e) => e.status === "queued");
  if (fromIndex < 0 || firstQueuedIndex < 0 || fromIndex === firstQueuedIndex) return order;
  order.splice(fromIndex, 1);
  const insertAt = fromIndex < firstQueuedIndex ? firstQueuedIndex - 1 : firstQueuedIndex;
  order.splice(insertAt, 0, id);
  return order;
}

// Reorder an entry before or after a target entry (used by drag-and-drop).
export function reorderEntry(
  entries: SingingEntry[],
  sourceId: string,
  targetId: string,
  position: "before" | "after" = "before",
) {
  const order = entries.map((e) => e.id);
  if (sourceId === targetId) return order;
  const fromIndex = order.indexOf(sourceId);
  if (fromIndex < 0 || !order.includes(targetId)) return order;
  order.splice(fromIndex, 1);
  const targetIndex = order.indexOf(targetId);
  order.splice(position === "before" ? targetIndex : targetIndex + 1, 0, sourceId);
  return order;
}

// Find the previous playable completed/skipped entry before the current song.
export function previousEntry(entries: SingingEntry[]): SingingEntry | undefined {
  const currentIndex = entries.findIndex((e) => e.status === "current" || e.status === "preparing");
  const isCandidate = (e: SingingEntry) => (e.status === "completed" || e.status === "skipped") && e.available;
  const before = currentIndex >= 0 ? entries.slice(0, currentIndex) : entries;
  for (let i = before.length - 1; i >= 0; i--) {
    if (isCandidate(before[i])) return before[i];
  }
  if (currentIndex >= 0) {
    for (let i = entries.length - 1; i >= 0; i--) {
      if (isCandidate(entries[i])) return entries[i];
    }
  }
  return undefined;
}

// Find the next playable queued entry.
export function nextEntry(entries: SingingEntry[]): SingingEntry | undefined {
  return entries.find((e) => e.status === "queued" && e.available);
}

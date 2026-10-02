export interface SingingEntry {
  id: string; asset_id: string; singer: string; key: number; rate: number; gains: Record<string, number>;
  status: "pending" | "queued" | "preparing" | "current" | "completed" | "skipped" | "rejected";
  available: boolean; prepared_asset_id?: string; preparation_failed?: boolean;
}
export interface SingingQueue { version: 1; revision: string; migrated: boolean; entries: SingingEntry[] }
export const singingStatus = { pending: "待审核", queued: "已排队", preparing: "准备演唱配方", current: "正在演唱", completed: "已完唱", skipped: "已跳过", rejected: "未接收" };

export function newRequestId() {
  return Array.from(crypto.getRandomValues(new Uint8Array(16)), value => value.toString(16).padStart(2, "0")).join("");
}

export function moveEntry(entries: SingingEntry[], id: string, direction: -1 | 1) {
  const order = entries.map(e => e.id), index = order.indexOf(id), target = index + direction;
  if (index >= 0 && target >= 0 && target < order.length) [order[index], order[target]] = [order[target], order[index]];
  return order;
}

import type { Project } from "./types";

export interface EditActions { save: () => Promise<unknown>; discard: () => void }
export interface SongContext { time: number; selectedTime?: number; zoom?: number; views?: Partial<Record<"lyrics" | "harmony", { selectedTime?: number; zoom?: number }>>; rate?: number; model?: string; openedAt?: number; practice?: { a: number | null; b: number | null; name: string; repeats: number; countIn: number; bpm: number; rest: number } }
export type WorkspaceTask = "import" | "align" | "lyrics-review" | "harmony-review" | "output";
export interface WorkspaceRoute { page: "create" | "library" | "stage" | "harmony" | "settings"; assetId?: string; tab?: "lyrics" | "mix" | "practice"; task?: WorkspaceTask }
export interface LibraryView { query: string; filter: string; anchor?: string; scroll: number }
export interface LocalDraft<T> { revision: string; fingerprint?: string; model?: string; value: T; savedAt: number }
const contexts = new Map<string, SongContext>();
let lastContextWrite = 0;

export function readLocal<T>(key: string): T | undefined {
  try { return JSON.parse(localStorage.getItem(key) || "null") ?? undefined; } catch { return undefined; }
}
export function writeLocal(key: string, value: unknown): boolean {
  try {
    if (value === undefined) localStorage.removeItem(key);
    else localStorage.setItem(key, JSON.stringify(value));
    return true;
  } catch { return false; }
}
export function readSession<T>(key: string): T | undefined {
  try { return JSON.parse(sessionStorage.getItem(key) || "null") ?? undefined; } catch { return undefined; }
}
export function writeSession(key: string, value: unknown) {
  try { if (value === undefined) sessionStorage.removeItem(key); else sessionStorage.setItem(key, JSON.stringify(value)); } catch {}
}
export function libraryView(value: Partial<LibraryView> | undefined): LibraryView {
  return { query: typeof value?.query === "string" ? value.query.slice(0, 200) : "", filter: ["all", "project", "可播放", "待对齐", "待复核", "输出过期"].includes(value?.filter || "") ? value!.filter! : "all", anchor: typeof value?.anchor === "string" ? value.anchor : undefined, scroll: Number.isFinite(value?.scroll) && value!.scroll! >= 0 ? value!.scroll! : 0 };
}
export function songView(assetId: string, view: "lyrics" | "harmony") {
  const context = songContext(assetId);
  return { ...context, ...context.views?.[view] };
}
export function rememberView(assetId: string, view: "lyrics" | "harmony", update: { selectedTime?: number; zoom?: number }) {
  const views = songContext(assetId).views || {};
  rememberSong(assetId, { views: { ...views, [view]: { ...views[view], ...update } } });
}
export function songContext(assetId: string): SongContext {
  const value = contexts.get(assetId) || readLocal<SongContext>(`biliktv-context:${assetId}`);
  return value && Number.isFinite(value.time) && value.time >= 0 ? value : { time: 0 };
}
export function rememberSong(assetId: string, update: Partial<SongContext>, flush = false) {
  const value = { ...songContext(assetId), ...update };
  contexts.set(assetId, value);
  if (flush || Date.now() - lastContextWrite > 1000) {
    writeLocal(`biliktv-context:${assetId}`, value);
    lastContextWrite = Date.now();
  }
}
export function draftKey(assetId: string, kind: string, model = "") { return `biliktv-draft:${assetId}:${kind}:${model}`; }
export function nextReviewIndex(items: readonly { reviewed?: boolean }[], selected: number) {
  const next = items.findIndex((item, index) => index > selected && !item.reviewed);
  return next >= 0 ? next : items.findIndex(item => !item.reviewed);
}
export function draftMatches(draft: LocalDraft<unknown>, revision: string, fingerprint?: string, model?: string) {
  return draft.revision === revision && draft.fingerprint === fingerprint && draft.model === model;
}
export function projectEdits(project: Project) {
  return Object.fromEntries(["revision", "title", "language", "cues", "reference", "singers", "role_colors", "singer_mode", "subtitle_style", "lyrics_search", "mix_settings", "practice_bookmarks"]
    .filter(key => project[key] !== undefined).map(key => [key, project[key]]));
}
export function parseRoute(value: unknown): WorkspaceRoute | undefined {
  if (!value || typeof value !== "object") return undefined;
  const route = value as WorkspaceRoute;
  if (!["create", "library", "stage", "harmony", "settings"].includes(route.page)) return undefined;
  if (route.assetId !== undefined && (typeof route.assetId !== "string" || !/^[a-zA-Z0-9_-]{1,128}$/.test(route.assetId))) return undefined;
  if (route.tab !== undefined && !["lyrics", "mix", "practice"].includes(route.tab)) return undefined;
  if (route.task !== undefined && !["import", "align", "lyrics-review", "harmony-review", "output"].includes(route.task)) return undefined;
  return { page: route.page, ...(route.assetId ? { assetId: route.assetId } : {}), ...(route.tab ? { tab: route.tab } : {}), ...(route.task ? { task: route.task } : {}) };
}

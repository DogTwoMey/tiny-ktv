import type { Project } from "./types";

export interface EditActions { save: () => Promise<unknown>; discard: () => void }
export interface SongContext { time: number; selectedTime?: number; zoom?: number; rate?: number; model?: string; openedAt?: number; practice?: { a: number | null; b: number | null; name: string; repeats: number; countIn: number; bpm: number; rest: number } }
export interface WorkspaceRoute { page: "create" | "library" | "stage" | "harmony" | "settings"; assetId?: string; tab?: "lyrics" | "mix" | "practice" }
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
  return { page: route.page, ...(route.assetId ? { assetId: route.assetId } : {}), ...(route.tab ? { tab: route.tab } : {}) };
}

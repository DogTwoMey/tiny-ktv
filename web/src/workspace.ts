import type { Project } from "./types";

export interface EditActions {
  save: () => Promise<unknown>;
  discard: () => void;
}

export type StudioPage = "library" | "studio" | "stage" | "settings";
export type StudioTab = "mix" | "lyrics" | "practice" | "export";
export type WorkspaceTask = "import" | "align" | "lyrics-review" | "harmony-review" | "output";

export interface WorkspaceRoute {
  page: StudioPage;
  assetId?: string;
  tab?: StudioTab;
  task?: WorkspaceTask;
}

export interface LibraryView {
  query: string;
  filter: string;
  anchor?: string;
  scroll: number;
}

export interface SongContext {
  time: number;
  selectedTime?: number;
  zoom?: number;
  views?: Partial<Record<"lyrics" | "harmony", { selectedTime?: number; zoom?: number }>>;
  rate?: number;
  model?: string;
  openedAt?: number;
  practiceSubTab?: "drill" | "harmony";
  practice?: {
    a: number | null;
    b: number | null;
    name: string;
    repeats: number;
    countIn: number;
    bpm: number;
    rest: number;
  };
}

const contexts = new Map<string, SongContext>();
let lastContextWrite = 0;

export function readLocal<T>(key: string): T | undefined {
  try {
    const raw = localStorage.getItem(key);
    return raw ? (JSON.parse(raw) as T) : undefined;
  } catch {
    return undefined;
  }
}

export function writeLocal(key: string, value: unknown): boolean {
  try {
    if (value === undefined) localStorage.removeItem(key);
    else localStorage.setItem(key, JSON.stringify(value));
    return true;
  } catch {
    return false;
  }
}

export function readSession<T>(key: string): T | undefined {
  try {
    const raw = sessionStorage.getItem(key);
    return raw ? (JSON.parse(raw) as T) : undefined;
  } catch {
    return undefined;
  }
}

export function writeSession(key: string, value: unknown): void {
  try {
    if (value === undefined) sessionStorage.removeItem(key);
    else sessionStorage.setItem(key, JSON.stringify(value));
  } catch {
    // Ignore private-browsing storage quota limits.
  }
}

const VALID_FILTERS = new Set(["all", "stems", "todo", "exports"]);
const VALID_TASKS = new Set<WorkspaceTask>(["import", "align", "lyrics-review", "harmony-review", "output"]);
const SAFE_ID_RE = /^[\w-]+$/;

export function libraryView(value: Partial<LibraryView> | undefined): LibraryView {
  const filter = value?.filter && VALID_FILTERS.has(value.filter) ? value.filter : "all";
  return {
    query: value?.query || "",
    filter,
    anchor: value?.anchor && SAFE_ID_RE.test(value.anchor) ? value.anchor : undefined,
    scroll: value?.scroll && value.scroll > 0 ? value.scroll : 0,
  };
}

export function songContext(assetId: string): SongContext {
  const value = contexts.get(assetId) || readLocal<SongContext>(`biliktv-context:${assetId}`);
  return value && value.time >= 0 ? value : { time: 0 };
}

export function songView(assetId: string, view: "lyrics" | "harmony") {
  const context = songContext(assetId);
  return { ...context, ...context.views?.[view] };
}

export function rememberView(assetId: string, view: "lyrics" | "harmony", update: { selectedTime?: number; zoom?: number }) {
  const views = songContext(assetId).views || {};
  rememberSong(assetId, { views: { ...views, [view]: { ...views[view], ...update } } });
}

export function rememberSong(assetId: string, update: Partial<SongContext>, flush = false) {
  const value = { ...songContext(assetId), ...update };
  contexts.set(assetId, value);
  if (flush || Date.now() - lastContextWrite > 1000) {
    writeLocal(`biliktv-context:${assetId}`, value);
    lastContextWrite = Date.now();
  }
}

export function nextReviewIndex(items: readonly { reviewed?: boolean }[], selected: number) {
  const next = items.findIndex((item, index) => index > selected && !item.reviewed);
  return next >= 0 ? next : items.findIndex((item) => !item.reviewed);
}

export function projectEdits(project: Project): Partial<Project> {
  return {
    revision: project.revision,
    title: project.title,
    language: project.language,
    cues: project.cues,
    ...(project.reference !== undefined ? { reference: project.reference } : {}),
    ...(project.singers !== undefined ? { singers: project.singers } : {}),
    ...(project.role_colors !== undefined ? { role_colors: project.role_colors } : {}),
    ...(project.singer_mode !== undefined ? { singer_mode: project.singer_mode } : {}),
    ...(project.subtitle_style !== undefined ? { subtitle_style: project.subtitle_style } : {}),
    ...(project.lyrics_search !== undefined ? { lyrics_search: project.lyrics_search } : {}),
    ...(project.mix_settings !== undefined ? { mix_settings: project.mix_settings } : {}),
    ...(project.practice_bookmarks !== undefined ? { practice_bookmarks: project.practice_bookmarks } : {}),
  };
}

// Parse URL hash / history state, mapping legacy page names onto the unified 3+1 layout.
export function parseRoute(value: unknown): WorkspaceRoute | undefined {
  if (!value || typeof value !== "object") return undefined;
  const raw = value as Record<string, string | undefined>;
  let page = raw.page;
  let tab = raw.tab as StudioTab | undefined;
  const assetId = raw.assetId;
  const task = raw.task as WorkspaceTask | undefined;

  if (assetId !== undefined && (!assetId || !SAFE_ID_RE.test(assetId))) return undefined;
  if (task !== undefined && !VALID_TASKS.has(task)) return undefined;

  if (page === "create") page = "library";
  if (page === "harmony") {
    page = assetId ? "studio" : "library";
    if (assetId) tab = "practice";
  }
  if (page === "library" && assetId) {
    page = "studio";
  }
  if (!page || !["library", "studio", "stage", "settings"].includes(page)) return undefined;
  if (page === "studio" && !assetId) page = "library";
  if (tab && !["mix", "lyrics", "practice", "export"].includes(tab)) tab = "lyrics";

  return {
    page: page as StudioPage,
    ...(assetId ? { assetId } : {}),
    ...(page === "studio" ? { tab: tab || "lyrics" } : {}),
    ...(task ? { task } : {}),
  };
}

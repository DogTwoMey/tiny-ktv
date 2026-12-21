import type { Asset, Project, StudioPage, StudioTab, WorkspaceTask } from "./types";

export type { StudioPage, StudioTab, WorkspaceTask };

export interface EditActions {
  save: () => Promise<unknown>;
  discard: () => void;
  isSaving?: () => boolean;
}

export interface WorkspaceRoute {
  page: StudioPage;
  assetId?: string;
  tab?: StudioTab;
  task?: WorkspaceTask;
}

export function unfinishedCount(asset: Asset) {
  return Object.values(asset.todo ?? {}).reduce((sum, count) => sum + count, 0);
}

export const LIBRARY_SORTS = {
  opened: { label: "按最后访问时间排列", rank: (asset) => -(songContext(asset.id).openedAt || asset.created_at) },
  edited: { label: "按最后编辑时间排列", rank: (asset) => -(asset.edited_at ?? asset.created_at) },
  addedAsc: { label: "按添加时间 · 从早到晚", rank: (asset) => asset.created_at },
  addedDesc: { label: "按添加时间 · 从晚到早", rank: (asset) => -asset.created_at },
  todoAsc: { label: "按未完成项 · 从少到多", rank: unfinishedCount },
  todoDesc: { label: "按未完成项 · 从多到少", rank: (asset) => -unfinishedCount(asset) },
} satisfies Record<string, { label: string; rank: (asset: Asset) => number }>;

export function sortLibrary(assets: Asset[], sort: keyof typeof LIBRARY_SORTS) {
  const { rank } = LIBRARY_SORTS[sort];
  return assets
    .map((asset) => ({ asset, rank: rank(asset) }))
    .sort((a, b) => a.rank - b.rank)
    .map(({ asset }) => asset);
}

export interface LibraryFilterState {
  sort: keyof typeof LIBRARY_SORTS;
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

export function libraryView(value: Partial<LibraryFilterState> | undefined): LibraryFilterState {
  const filter = value?.filter && VALID_FILTERS.has(value.filter) ? value.filter : "all";
  return {
    sort: value?.sort && Object.hasOwn(LIBRARY_SORTS, value.sort) ? value.sort : "opened",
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

export function nextReviewIndex<T extends { reviewed?: boolean }>(
  items: readonly T[],
  selected: number,
  needsReview: (item: T, index: number) => boolean = (item) => !item.reviewed,
) {
  const next = items.findIndex((item, index) => index > selected && needsReview(item, index));
  return next >= 0 ? next : items.findIndex((item, index) => needsReview(item, index));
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

// Parse URL hash / history state, mapping legacy page and tab names onto the 3-tab Studio layout.
export function parseRoute(value: unknown): WorkspaceRoute | undefined {
  if (!value || typeof value !== "object") return undefined;
  const raw = value as Record<string, string | undefined>;
  let page = raw.page;
  let rawTab = raw.tab;
  const assetId = raw.assetId;
  let task = raw.task as WorkspaceTask | undefined;

  if (assetId !== undefined && (!assetId || !SAFE_ID_RE.test(assetId))) return undefined;
  if (task !== undefined && !VALID_TASKS.has(task)) return undefined;

  if (page === "create") page = "library";
  if (page === "harmony") {
    page = assetId ? "studio" : "library";
    if (assetId) rawTab = "harmony";
  }
  if (page === "library" && assetId) {
    page = "studio";
  }
  if (!page || !["library", "studio", "stage", "settings"].includes(page)) return undefined;
  if (page === "studio" && !assetId) page = "library";

  if (rawTab === "practice") {
    rawTab = task === "harmony-review" ? "harmony" : "mix";
  } else if (rawTab === "export") {
    rawTab = "mix";
    task = task || "output";
  }
  const tab: StudioTab =
    rawTab && ["mix", "lyrics", "harmony"].includes(rawTab)
      ? (rawTab as StudioTab)
      : task === "harmony-review"
        ? "harmony"
        : task === "output"
          ? "mix"
          : "lyrics";

  return {
    page: page as StudioPage,
    ...(assetId ? { assetId } : {}),
    ...(page === "studio" ? { tab } : {}),
    ...(task ? { task } : {}),
  };
}

import type { Settings } from "./types";
import { libraryView, readLocal, readSession, writeLocal, writeSession, type LibraryFilterState } from "./workspace";

const LIBRARY_VIEW_KEY = "biliktv-library-view";
const LIBRARY_SORT_KEY = "biliktv-preferences:library-sort";

const LYRICS_SOURCE_KEY = "biliktv-preferences:lyrics-source";
const LYRICS_SOURCES = new Set<Settings["lyrics_source"]>(["transcribe", "import", "online", "video", "none"]);

export function restoreLyricsSource(fallback: Settings["lyrics_source"]) {
  const source = readLocal<Settings["lyrics_source"]>(LYRICS_SOURCE_KEY);
  return source && LYRICS_SOURCES.has(source) ? source : fallback;
}

export function rememberLyricsSource(source: Settings["lyrics_source"]) {
  writeLocal(LYRICS_SOURCE_KEY, source);
}

export function restoreLibraryView() {
  const session = readSession<Partial<LibraryFilterState>>(LIBRARY_VIEW_KEY);
  const sort = readLocal<LibraryFilterState["sort"]>(LIBRARY_SORT_KEY);
  return libraryView({ ...session, sort: typeof sort === "string" ? sort : session?.sort });
}

export function rememberLibraryView(previous: LibraryFilterState, next: LibraryFilterState) {
  if (next.sort !== previous.sort) writeLocal(LIBRARY_SORT_KEY, next.sort);
  writeSession(LIBRARY_VIEW_KEY, next);
}

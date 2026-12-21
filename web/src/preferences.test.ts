import { afterEach, expect, it, vi } from "vitest";
import { creationDefaults } from "./features/library/creation";
import { rememberLibraryView, rememberLyricsSource, restoreLibraryView } from "./preferences";
import { defaults } from "./types";

afterEach(() => vi.unstubAllGlobals());

it("remembers each lyric choice immediately and keeps it through temporary capability changes", () => {
  const local = new Map<string, string>();
  vi.stubGlobal("localStorage", { getItem: local.get.bind(local), setItem: local.set.bind(local) });
  const ready = { dlna: false, online_lyrics: true };
  for (const source of ["import", "none", "transcribe", "online", "video"] as const) {
    rememberLyricsSource(source);
    expect(creationDefaults(defaults, ready).lyrics).toBe(source);
  }
  expect(creationDefaults(defaults, { ...ready, ai: { vision: false } }).lyrics).toBe("transcribe");
  expect(creationDefaults(defaults, ready).lyrics).toBe("video");

  vi.stubGlobal("localStorage", { getItem: () => '"obsolete"' });
  expect(creationDefaults({ ...defaults, lyrics_source: "import" }, ready).lyrics).toBe("import");
});

it("restores only the last library sort across sessions", () => {
  const local = new Map<string, string>();
  const session = new Map<string, string>();
  for (const [name, store] of [["localStorage", local], ["sessionStorage", session]] as const) {
    vi.stubGlobal(name, { getItem: store.get.bind(store), setItem: store.set.bind(store) });
  }

  const initial = restoreLibraryView();
  expect(initial.sort).toBe("opened");
  const first = { ...initial, sort: "edited", query: "song", filter: "todo", scroll: 120 } as const;
  rememberLibraryView(initial, first);
  expect(restoreLibraryView()).toEqual(first);
  expect([...local.values()]).toEqual(['"edited"']);
  rememberLibraryView(first, { ...first, sort: "addedDesc" });
  session.clear();
  expect(restoreLibraryView()).toEqual({ ...initial, sort: "addedDesc" });

  vi.stubGlobal("localStorage", { getItem: () => '"obsolete"' });
  expect(restoreLibraryView()).toEqual(initial);
});

import { describe, expect, it } from "vitest";
import { lyricCandidates, referenceLyrics, selectSearchProvider } from "./lyricSearch";

describe("lyric search provider contract", () => {
  it("keeps a usable search partner when switching to the DeepSeek organizer", () => {
    expect(selectSearchProvider("DeepSeek", "OpenAI")).toBe("OpenAI");
    expect(selectSearchProvider("DeepSeek", "Gemini")).toBe("Gemini");
    expect(selectSearchProvider("DeepSeek", "DeepSeek")).toBe("Qwen");
    expect(selectSearchProvider("Gemini", "Qwen")).toBe("Gemini");
  });
  it("makes only a retrieved lyric result available for application", () => {
    const result = { text: "Search found a page but no lyrics", sources: [] };
    for (const status of ["page_found", "not_found", "unverified", ""]) {
      expect(referenceLyrics({ ...result, status })).toBe("");
    }
    expect(
      referenceLyrics({
        text: "First line\nSecond line",
        sources: [],
        status: "lyrics_found",
      }),
    ).toBe("First line\nSecond line");
  });
  it("offers only lyric editions with usable source links", () => {
    const candidate = { song: "Song", artist: "Singer", version: "Live", text: "Verse", status: "lyrics_found", sources: [{ title: "Release", url: "https://example.org" }] };
    const result = lyricCandidates({ text: "", status: "lyrics_found", sources: [], candidates: [candidate, { ...candidate, status: "page_found" }, { ...candidate, sources: [] }] });
    expect(result).toEqual([candidate]);
  });
});

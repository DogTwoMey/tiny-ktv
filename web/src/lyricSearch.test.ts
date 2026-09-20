import { describe, expect, it } from "vitest";
import { referenceLyrics, selectSearchProvider } from "./lyricSearch";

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
});

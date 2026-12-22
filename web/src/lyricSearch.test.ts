import { describe, expect, it } from "vitest";
import { lyricCandidates, normalizeLyricSongTitle, referenceLyrics, needsSearchPartner, visibleLyricLength, wrapLyrics } from "./lyricSearch";

describe("lyric search provider contract", () => {
  it("searches the song rather than leading video labels", () => {
    expect(normalizeLyricSongTitle("【原神生日会】提瓦特民谣")).toBe("提瓦特民谣");
    expect(normalizeLyricSongTitle(" [Live]【演唱会】 春风 ")).toBe("春风");
    expect(normalizeLyricSongTitle("【唯一的歌名】")).toBe("【唯一的歌名】");
  });
  it("supports native search for both DeepSeek presets on Responses", () => {
    expect(needsSearchPartner("deepseek-flash", "https://api.deepseek.com/responses")).toBe(false);
    expect(needsSearchPartner("deepseek-v4-pro", "https://api.deepseek.com/responses/")).toBe(false);
    expect(needsSearchPartner("deepseek-v4-pro", "https://example.org/chat/completions")).toBe(true);
    expect(needsSearchPartner("deepseek-flash", "https://example.org/chat/completions")).toBe(false);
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

it("wraps long plain-text lines and protects LRC time tags", () => {
  expect(wrapLyrics("望墙边春草迭　百无聊赖最轻闲", 12)).toBe("望墙边春草迭\n百无聊赖最轻闲");
  expect(wrapLyrics("春风吹过，花开满城", 6)).toBe("春风吹过，\n花开满城");
  expect(visibleLyricLength("{你好|nǐ hǎo}世界")).toBe(4);
  expect(wrapLyrics("{你好|nǐ hǎo}世界，春风吹过", 6)).toBe("{你好|nǐ hǎo}世界，\n春风吹过");
  expect(() => wrapLyrics("[00:12.00]春风吹过，花开满城", 6)).toThrow("LRC");
});

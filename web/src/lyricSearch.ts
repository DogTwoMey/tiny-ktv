import { parseLrc } from "./lyrics";

// Drop leading video labels before searching for the song itself.
export function normalizeLyricSongTitle(title: string): string {
  const trimmed = title.trim();
  return trimmed.replace(/^(?:(?:【[^】]+】|\[[^\]]+\])\s*)+/u, "").trim() || trimmed;
}

export interface LyricSearchResult {
  song?: string;
  artist?: string;
  text: string;
  status: string;
  sources: { title: string; url: string }[];
  candidates?: LyricCandidate[];
  provider?: string;
  retrieved_at?: string;
}

export interface LyricCandidate {
  song: string;
  artist: string;
  version: string;
  text: string;
  status: string;
  sources: { title: string; url: string }[];
  matches?: { artist: string; version: string };
  duration?: number;
  synced_lrc?: string;
}

// Keep source-backed editions separate until the user chooses a recording.
export function lyricCandidates(result: LyricSearchResult): LyricCandidate[] {
  const editions = (result.candidates || [])
    .map((candidate) => ({
      ...candidate,
      sources: (candidate.sources?.length ? candidate.sources : result.sources || []).filter((source) =>
        /^https?:\/\//.test(source.url),
      ),
    }))
    .filter((candidate) => candidate.status === "lyrics_found" && candidate.text.trim() && candidate.sources.length);
  if (editions.length) return editions;
  const text = referenceLyrics(result);
  const sources = (result.sources || []).filter((source) => /^https?:\/\//.test(source.url));
  return text.trim() && sources.length
    ? [{ song: result.song || "", artist: result.artist || "", version: "", text, sources, status: "lyrics_found" }]
    : [];
}

export const lrcLimit = 100000;
export const plainLyricsLimit = 10000;

export function candidateLyrics(candidate: LyricCandidate, duration: number): string {
  const { text, synced_lrc, duration: recorded } = candidate;
  if (!synced_lrc || synced_lrc.length > lrcLimit || !recorded || Math.abs(recorded - duration) > 2) return text;
  try {
    parseLrc(synced_lrc, duration);
    return synced_lrc;
  } catch {
    return text;
  }
}

export function needsSearchPartner(model?: string, endpoint?: string): boolean {
  return model?.trim() === "deepseek-v4-pro" && !endpoint?.trim().match(/\/responses\/*$/);
}

// Missing-result explanations must never become an editable lyric candidate.
export function referenceLyrics(result: LyricSearchResult): string {
  return result.status === "lyrics_found" ? result.text || "" : "";
}

const lyricUnits = (line: string) => (line.match(/\{[^{}|]+\|[^{}|]+\}|./gu) || []).map(raw => {
  const display = raw.startsWith("{") ? raw.slice(1, -1).split("|")[0] : raw;
  return { raw, length: Array.from(display).length, breakAfter: /[，。！？、；：,.!?;:\s]$/u.test(display) };
});

// Count the sung text, excluding optional ruby notation.
export function visibleLyricLength(line: string): number {
  return lyricUnits(line).reduce((total, unit) => total + unit.length, 0);
}

// Split lyric lines at a readable boundary without breaking a ruby group.
export function wrapLyrics(text: string, limit: number): string {
  if (!Number.isInteger(limit) || limit < 6 || limit > 80) throw new Error("每句长度须为 6 至 80 字。");
  if (/\[\d+:\d/.test(text)) throw new Error("LRC 已包含行时间，请在歌词时间轴中拆句。");
  return text.split(/\r?\n/).flatMap((line) => {
    const result: string[] = [];
    let units = lyricUnits(line.trim());
    while (units.reduce((total, unit) => total + unit.length, 0) > limit) {
      let length = 0, cut = 0, boundary = 0;
      for (let i = 0; i < units.length && length + units[i].length <= limit; i++) {
        length += units[i].length;
        cut = i + 1;
        if (length >= limit * .5 && units[i].breakAfter) boundary = cut;
      }
      if (!cut) throw new Error("注音词组超过单句长度，请先手动拆分词组。");
      result.push(units.slice(0, boundary || cut).map(unit => unit.raw).join("").trim());
      units = units.slice(boundary || cut);
      while (units[0]?.raw === " ") units.shift();
    }
    result.push(units.map(unit => unit.raw).join(""));
    return result;
  }).join("\n");
}

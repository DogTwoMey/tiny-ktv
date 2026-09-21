export const searchProviders = ["Qwen", "OpenAI", "Gemini"] as const;

export interface LyricSearchResult {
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
}

// Keep source-backed editions separate until the user chooses a recording.
export function lyricCandidates(result: LyricSearchResult): LyricCandidate[] {
  return (result.candidates || []).filter(candidate => candidate.status === "lyrics_found" && candidate.text.trim() && candidate.sources.some(source => /^https?:\/\//.test(source.url)));
}

// DeepSeek organizes a result from a separately configured search provider.
export function selectSearchProvider(
  provider: string,
  current: string,
): string {
  if (provider !== "DeepSeek") return provider;
  return searchProviders.some((name) => name === current) ? current : "Qwen";
}

// Missing-result explanations must never become an editable lyric candidate.
export function referenceLyrics(result: LyricSearchResult): string {
  return result.status === "lyrics_found" ? result.text || "" : "";
}

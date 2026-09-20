export const searchProviders = ["Qwen", "OpenAI", "Gemini"] as const;

export interface LyricSearchResult {
  text: string;
  status: string;
  sources: { title: string; url: string }[];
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

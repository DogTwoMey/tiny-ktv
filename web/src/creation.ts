import type { Settings, StudioCapabilities } from "./types";

// Choose a working default lyric source based on actual host readiness.
export function smartLyricsSource(
  preferred: Settings["lyrics_source"],
  capabilities?: StudioCapabilities,
): Settings["lyrics_source"] {
  if (preferred === "online" && capabilities && !capabilities.online_lyrics) {
    return capabilities.ai?.transcription === false ? "import" : "transcribe";
  }
  if (preferred === "transcribe" && capabilities?.ai?.transcription === false) {
    return capabilities.online_lyrics ? "online" : "import";
  }
  return preferred;
}

export function creationDefaults(settings: Settings, capabilities?: StudioCapabilities) {
  const aiSep = capabilities?.ai?.separation !== false;
  return {
    mode: settings.default_mode === "none" || !aiSep ? ("none" as const) : ("all" as const),
    lyrics: smartLyricsSource(settings.lyrics_source, capabilities),
    language: settings.language,
    model: settings.model,
    singerMode: settings.singer_mode,
  };
}

export function mergeCreationDefaults<T extends Record<string, unknown>>(
  current: T,
  defaults: T,
  touched: ReadonlySet<keyof T>,
): T {
  return Object.fromEntries(
    Object.keys(defaults).map((key) => [key, touched.has(key) ? current[key] : defaults[key]]),
  ) as T;
}

export function isCompleteSource(text: string) {
  return /(?:BV[A-Za-z0-9]{10}|av\d+)(?:\b|$)|https?:\/\/(?:www\.|m\.)?(?:bilibili\.com\/video\/|b23\.tv\/)[^\s]+/i.test(
    text.trim(),
  );
}

import { restoreLyricsSource } from "../../preferences";
import type { Settings, StudioCapabilities } from "../../types";

// Choose a working default lyric source based on actual host readiness.
export function smartLyricsSource(
  preferred: Settings["lyrics_source"],
  capabilities?: StudioCapabilities,
): Settings["lyrics_source"] {
  if (preferred === "video" && capabilities?.ai?.vision === false) {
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
    lyrics: smartLyricsSource(restoreLyricsSource(settings.lyrics_source), capabilities),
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

// Detect complete HTTP(S) URLs or recognized shorthand video IDs without coupling exclusively to one platform.
export function isCompleteSource(text: string): boolean {
  const trimmed = text.trim();
  if (!trimmed) return false;
  if (/(?:^|\b)(?:BV[A-Za-z0-9]{10}|av\d+)(?:\b|$)/i.test(trimmed)) return true;
  const match = trimmed.match(/https?:\/\/([^\s<>"“”‘’【】]+)/i);
  if (!match) return false;
  try {
    const parsed = new URL(match[0].replace(/[。，、；;！!？?）)\]\}]+$/, ""));
    return Boolean(parsed.hostname && parsed.hostname.includes(".") && parsed.pathname.length > 1);
  } catch {
    return false;
  }
}

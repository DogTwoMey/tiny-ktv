import type { Settings } from "./types";

export function creationDefaults(settings: Settings) {
  return { mode: settings.default_mode === "none" ? "none" as const : "all" as const, lyrics: settings.lyrics_source, language: settings.language, model: settings.model, singerMode: settings.singer_mode };
}
export function mergeCreationDefaults<T extends Record<string, unknown>>(current: T, defaults: T, touched: ReadonlySet<keyof T>): T {
  return Object.fromEntries(Object.keys(defaults).map(key => [key, touched.has(key) ? current[key] : defaults[key]])) as T;
}
export function isCompleteSource(text: string) {
  return /(?:BV[A-Za-z0-9]{10})(?:\b|$)|https?:\/\/(?:www\.)?(?:bilibili\.com\/video\/|b23\.tv\/)[^\s]+/i.test(text.trim());
}

import type { PracticeBookmark } from "./types";

export function practiceDelay(bookmark: Pick<PracticeBookmark, "count_in" | "bpm" | "rate" | "rest">, first: boolean) {
  if (![bookmark.bpm, bookmark.rate, bookmark.rest].every(Number.isFinite) || bookmark.bpm < 40 || bookmark.bpm > 240 || bookmark.rate < .5 || bookmark.rate > 1.5 || bookmark.rest < 0 || bookmark.rest > 30 || !Number.isInteger(bookmark.count_in) || bookmark.count_in < 0 || bookmark.count_in > 12) throw new Error("练习参数无效");
  return (first ? 0 : bookmark.rest) + bookmark.count_in * 60 / bookmark.bpm / bookmark.rate;
}

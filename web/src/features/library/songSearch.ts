import type { Asset } from "../../types";

export function matchesSong(song: Pick<Asset, "title" | "song" | "artist">, query: string) {
  if (!query.trim()) return true;
  const text = `${song.title} ${song.song || ""} ${song.artist || ""}`.normalize("NFKC").toLocaleLowerCase();
  return query.normalize("NFKC").toLocaleLowerCase().trim().split(/\s+/).every(term => text.includes(term));
}

export function isPlayable(asset: Asset) {
  return asset.kind !== "bundle" && !asset.readiness?.some(status => status === "媒体不可用" || status === "工程不可用");
}

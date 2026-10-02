import type { Project } from "./types";

interface TrackInterval { start: number; end: number }

export interface TrackMixState {
  id: string;
  gain: number;
  muted: boolean;
  solo: boolean;
  parentId?: string;
  singerId?: string;
  segments?: TrackInterval[];
  unassignedSegments?: TrackInterval[];
}

export type TrackPreset = "original" | "instrumental";

const starting = new WeakSet<HTMLAudioElement>();
const failed = new WeakSet<HTMLAudioElement>();
const lastVolume = new WeakMap<HTMLAudioElement, number>();
const startTicket = new WeakMap<HTMLAudioElement, object>();

// Group identified singers into controls over their gender stem's lyric intervals.
export function singerTracksForProject(project?: Pick<Project, "cues" | "singer_mode"> | null): TrackMixState[] {
  const singers = new Map<string, TrackMixState>();
  for (const cue of project?.cues || []) {
    if (!cue.singer_id || (cue.role !== "male" && cue.role !== "female") || cue.end <= cue.start) continue;
    const id = `singer:${cue.singer_id}`;
    let singer = singers.get(id);
    if (!singer) {
      singer = { id, parentId: cue.role, singerId: cue.singer_id, segments: [], gain: 1, muted: false, solo: false };
      singers.set(id, singer);
    }
    if (singer.parentId === cue.role) singer.segments!.push({ start: cue.start, end: cue.end });
  }
  return [...singers.values()];
}

// Resolve parent controls and time-gated singer gains without duplicating a shared stem.
export function effectiveTrackVolumes(tracks: readonly TrackMixState[], masterVolume: number, time?: number, ceiling = 1): Record<string, number> {
  const hasSolo = tracks.some((track) => track.solo);
  const master = Number.isFinite(masterVolume) ? Math.max(0, Math.min(1, masterVolume)) : 0;
  return Object.fromEntries(tracks.filter(track => !track.parentId).map(track => {
    const children = tracks.filter(child => child.parentId === track.id);
    const childSolo = !track.solo && children.some(child => child.solo);
    let factor = 1;
    if (time !== undefined && children.length) {
      const containsTime = (segment: TrackInterval) => time >= segment.start && time < segment.end;
      const active = children.filter(child => child.segments?.some(containsTime));
      const anonymous = track.unassignedSegments?.some(containsTime);
      const levels = active.map(child => child.muted || (childSolo && !child.solo) ? 0 : child.gain);
      if (anonymous) levels.push(childSolo ? 0 : 1);
      // NOTE: Overlapping identities share one physical stem, so use one maximum gain.
      factor = levels.length ? Math.max(...levels) : childSolo ? 0 : 1;
    }
    return [track.id, track.muted || (hasSolo && !track.solo && !childSolo) || !Number.isFinite(track.gain * factor)
      ? 0 : Math.max(0, Math.min(ceiling, track.gain * factor * master))];
  }));
}

// Select a familiar audition mix without changing each track's chosen gain.
export function applyTrackPreset(tracks: readonly TrackMixState[], preset: TrackPreset): TrackMixState[] {
  const selected = preset === "original" ? "source" : "instrumental";
  return tracks.map((track) => ({ ...track, muted: track.parentId ? track.muted : track.id !== selected, solo: false }));
}

// Preserve singer adjustments and solo gap behavior in the export recipe.
export function exportSingerMix(tracks: readonly TrackMixState[]): { singerGains: Record<string, number>; singerSolo: string[] } {
  const singerGains: Record<string, number> = {};
  const singerSolo: string[] = [];
  for (const child of tracks.filter(track => track.parentId && track.singerId)) {
    const parent = tracks.find(track => track.id === child.parentId);
    const isolate = !parent?.solo && tracks.some(track => track.parentId === child.parentId && track.solo);
    const gain = child.muted || (isolate && !child.solo) || !Number.isFinite(child.gain) ? 0 : Math.max(0, Math.min(1, child.gain));
    if (gain !== 1) singerGains[child.singerId!] = gain;
    if (isolate && child.solo) singerSolo.push(child.singerId!);
  }
  return { singerGains, singerSolo };
}

// Convert the audible track mix to the project's export gain recipe in decibels.
export function exportTrackGains(tracks: readonly TrackMixState[], availableIds: readonly string[]): Record<string, number> {
  const volumes = effectiveTrackVolumes(tracks, 1, undefined, 10 ** (12 / 20));
  return Object.fromEntries(availableIds.filter((id) => volumes[id] > 0).map((id) => [
    id, Math.max(-60, Math.round(20 * Math.log10(volumes[id]) * 10) / 10),
  ]));
}

interface SyncOptions {
  forceSeek?: boolean;
  onError?: (id: string) => void;
  setVolume?: (audio: HTMLAudioElement, gain: number) => void;
}

// Follow the video clock for every audible stem; the caller controls the video's own audio.
export function syncTrackAudio(
  video: HTMLMediaElement,
  elements: Record<string, HTMLAudioElement | null>,
  tracks: readonly TrackMixState[],
  masterVolume: number,
  options: SyncOptions = {},
): void {
  const volumes = effectiveTrackVolumes(tracks, masterVolume, video.currentTime, options.setVolume ? 10 ** (12 / 20) : 1);
  for (const track of tracks.filter(track => !track.parentId)) {
    const audio = elements[track.id];
    if (!audio) continue;
    const volume = volumes[track.id];
    if (volume > 0 && lastVolume.get(audio) === 0) failed.delete(audio);
    lastVolume.set(audio, volume);
    if (options.setVolume) options.setVolume(audio, volume); else audio.volume = volume;
    audio.playbackRate = video.playbackRate;
    if (video.paused || video.ended || volume === 0) {
      startTicket.delete(audio);
      audio.pause();
      if (video.paused) failed.delete(audio);
    }
    if (volume > 0 && (options.forceSeek || Math.abs(audio.currentTime - video.currentTime) > 0.15)) {
      try { audio.currentTime = video.currentTime; }
      catch { /* Metadata may still be loading; the next sync will retry. */ }
    }
    if (video.paused || video.ended || volume === 0 || !audio.paused || starting.has(audio) || failed.has(audio)) continue;
    const ticket = {};
    startTicket.set(audio, ticket);
    starting.add(audio);
    try {
      Promise.resolve(audio.play()).catch(() => {
        if (startTicket.get(audio) === ticket && !video.paused && !video.ended && audio.volume > 0) {
          failed.add(audio);
          options.onError?.(track.id);
        }
      }).finally(() => {
        starting.delete(audio);
        if (startTicket.get(audio) === ticket) startTicket.delete(audio);
      });
    } catch {
      starting.delete(audio);
      if (startTicket.get(audio) === ticket && !video.paused && !video.ended && audio.volume > 0) {
        failed.add(audio);
        options.onError?.(track.id);
      }
      startTicket.delete(audio);
    }
  }
}

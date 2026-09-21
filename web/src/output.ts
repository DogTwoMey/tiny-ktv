import type { Asset, Project, Settings } from "./types";
export interface PlaybackClock { time: number; playing: boolean; rate: number }
export interface OutputState extends PlaybackClock {
  asset: Asset;
  project?: Project | null;
  settings: Settings;
  stale: boolean;
  expires: number;
  overlay: boolean;
  server_time: number;
  updated_at: number;
  media_revision?: string;
}

// A receiver advances only within the sender heartbeat window.
export function outputTime(state: OutputState, elapsed: number) {
  if (!state.playing || state.stale) return state.time;
  const remaining = Math.max(0, 10 - (state.server_time - state.updated_at));
  const time = state.time + Math.max(0, Math.min(elapsed, remaining)) * state.rate;
  return state.project ? Math.min(state.project.duration, time) : time;
}

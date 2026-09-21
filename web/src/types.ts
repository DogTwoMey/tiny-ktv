export interface Word {
  text: string;
  start: number;
  end: number;
}
export interface Token {
  text: string;
  ruby: string;
}
export type LyricRole = "lead" | "male" | "female" | "duet";
export interface Cue {
  start: number;
  end: number;
  tokens: Token[];
  words?: Word[];
  role?: LyricRole;
  word_timing_source?: "manual" | "aligned";
  reviewed: boolean;
  [key: string]: unknown;
}
export interface LyricStyle {
  mode: "static" | "sweep" | "karaoke";
  font_size: number;
  color: string;
  bottom: number;
  next_line: boolean;
  countdown: boolean;
  font_family?: string;
}
export interface Project {
  preview?: string;
  version: number;
  revision?: string;
  title: string;
  language: string;
  video: string;
  audio: string;
  duration: number;
  key: number;
  cues: Cue[];
  subtitle_style?: LyricStyle;
  [key: string]: unknown;
}
export interface Settings {
  theme: "dark" | "light" | "system";
  default_mode: "all" | "none" | "male" | "female";
  default_key: number;
  lyrics_source: "transcribe" | "import" | "none";
  language: "auto" | "zh" | "ja" | "en" | "ko" | "fr" | "es" | "de" | "ru" | "it" | "pt" | "th";
  model: "turbo" | "small" | "large-v3";
  lyric_font_size: number;
  lyric_color: string;
  lyric_offset: number;
  show_next_line: boolean;
  auto_play_next: boolean;
  [key: string]: unknown;
}
export interface Job {
  retryable?: boolean;
  id: string;
  title: string;
  status:
    "queued" | "running" | "review" | "completed" | "failed" | "cancelled";
  stage: string;
  created_at: number;
  error?: string;
  asset_id?: string;
}
export interface Asset {
  id: string;
  title: string;
  kind: "video" | "project" | "bundle" | "audio";
  url?: string;
  created_at: number;
}
export interface StudioState {
  jobs: Job[];
  library: Asset[];
  settings: Settings;
  capabilities: { bilibili: boolean; dlna: boolean };
}
export interface Resolved {
  link: string;
  title: string;
  provider: string;
  selected_page?: number;
  pages: { page: number; part: string }[];
}
export interface CastDevice {
  id: string;
  name: string;
}
export const defaults: Settings = {
  theme: "light",
  default_mode: "all",
  default_key: 0,
  lyrics_source: "transcribe",
  language: "auto",
  model: "turbo",
  lyric_font_size: 48,
  lyric_color: "#8FB6C6",
  lyric_offset: 0,
  show_next_line: true,
  auto_play_next: true,
};

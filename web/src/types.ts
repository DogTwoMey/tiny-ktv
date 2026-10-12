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
  timing_blocks?: Word[];
  role?: LyricRole;
  singer_id?: string;
  role_source?: "auto" | "manual";
  role_score?: number;
  singer_score?: number;
  word_timing_source?: "manual" | "aligned";
  alignment?: { estimated?: boolean; [key: string]: unknown };
  reviewed: boolean;
  [key: string]: unknown;
}
export interface LyricStyle {
  mode: "static" | "sweep" | "karaoke";
  layout?: "center" | "ktv";
  show_chords?: boolean;
  font_size: number;
  color: string;
  bottom: number;
  next_line: boolean;
  countdown: boolean;
  font_family?: string;
}
export interface PracticeBookmark {
  id: string; name: string; start: number; end: number; rate: number;
  repeats: number; count_in: number; bpm: number; rest: number;
}
export interface Project {
  practice_bookmarks?: PracticeBookmark[];
  preview?: string;
  version: number;
  revision?: string;
  title: string;
  language: string;
  video: string;
  audio: string;
  stems?: Record<string, string>;
  separation_mode?: "all" | "none" | "male" | "female";
  duration: number;
  key: number;
  cues: Cue[];
  reference?: { text: string; status?: string; reviewed?: boolean };
  singers?: Record<string, { display_name: string; color?: string }>;
  singer_identity?: {
    version: number;
    identities: { singer_id: string; display_name: string; character_id?: string | null; voicebank_id?: string | null }[];
    events: { cue_index: number; start: number; end: number; status: "known_identity" | "unknown_identity" | "overlap_detected" | "insufficient_evidence";
      singer_id: string | null; candidates: { singer_id: string; score: number }[] }[];
    receipt: Record<string, unknown>;
  };

  role_colors?: Partial<Record<LyricRole, string>>;
  singer_mode?: "off" | "gender" | "voices";
  subtitle_style?: LyricStyle;
  [key: string]: unknown;
}
export interface Settings {
  theme: "dark" | "light" | "system";
  default_mode: "all" | "none" | "male" | "female";
  default_key: number;
  lyrics_source: "online" | "transcribe" | "import" | "none";
  language: "auto" | "zh" | "ja" | "en" | "ko" | "fr" | "es" | "de" | "ru" | "it" | "pt" | "th";
  model: "turbo" | "small" | "large-v3";
  singer_mode: "off" | "gender" | "voices";
  lyric_font_size: number;
  lyric_color: string;
  lyric_offset: number;
  show_next_line: boolean;
  auto_play_next: boolean;
  [key: string]: unknown;
}
export interface Job {
  project_id?: string;
  source_asset_id?: string;
  retryable?: boolean;
  operation?: string;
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
  project_id?: string;
  id: string;
  title: string;
  kind: "video" | "project" | "bundle" | "audio";
  url?: string;
  created_at: number;
  readiness?: string[];
  todo?: Partial<Record<import("./workspace").WorkspaceTask, number>>;
  source_asset_id?: string;
}
export interface StudioState {
  queue?: import("./party").SingingQueue;
  jobs: Job[];
  library: Asset[];
  settings: Settings;
  capabilities: { bilibili: boolean; dlna: boolean };
}
export interface Resolved {
  link: string;
  title: string;
  song?: string;
  artist?: string;
  provider: string;
  selected_page?: number;
  pages: { page: number; part: string }[];
}
export interface CastDevice {
  id: string;
  name: string;
  address?: string;
}
export const defaults: Settings = {
  theme: "light",
  default_mode: "all",
  default_key: 0,
  lyrics_source: "online",
  language: "auto",
  model: "turbo",
  singer_mode: "gender",
  lyric_font_size: 48,
  lyric_color: "#8FB6C6",
  lyric_offset: 0,
  show_next_line: true,
  auto_play_next: true,
};

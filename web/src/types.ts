import type { SingingQueue } from "./party";
import type { WorkspaceTask } from "./workspace";

// #region Lyrics & Timeline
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

export interface CueAlignment {
  uncertain?: boolean;
  probability?: number;
  estimated?: boolean;
  word_detail?: string;
}

export interface KanaCheckReport {
  signature: string;
  confirmed_signature?: string;
  expected: string;
  heard: string;
  status: "match" | "difference" | "empty" | "unsupported" | "long" | "unreliable";
  similarity?: number;
}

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
  alignment?: CueAlignment;
  kana_check?: KanaCheckReport;
  overlap_state?: string;
  reviewed: boolean;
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
// #endregion

// #region Mixing, Harmony & Project
export interface MixMarker {
  time: number;
  label: string;
}

export interface MixSettings {
  key: number;
  tempo: number;
  gains: Record<string, number>;
  singer_gains?: Record<string, number>;
  singer_solo?: string[];
  sample_rate: 44100 | 48000;
  quality: "standard" | "rubberband";
  bpm: number | null;
  beats_per_bar: number;
  beat_offset: number;
  click_source?: "fixed" | "structure";
  markers: MixMarker[];
  click: boolean;
}

export interface PracticeBookmark {
  id: string;
  name: string;
  start: number;
  end: number;
  rate: number;
  repeats: number;
  count_in: number;
  bpm: number;
  rest: number;
}

export interface LyricReference {
  text: string;
  retrieved_text?: string;
  sources?: { title: string; url: string }[];
  status?: string;
  reviewed?: boolean;
  song?: string;
  artist?: string;
  version?: string;
  provider?: string;
  retrieved_at?: string;
}

export interface SingerIdentityAnalysis {
  version: number;
  identities: {
    singer_id: string;
    display_name: string;
    character_id?: string | null;
    voicebank_id?: string | null;
  }[];
  events: {
    cue_index: number;
    start: number;
    end: number;
    status: "known_identity" | "unknown_identity" | "overlap_detected" | "insufficient_evidence";
    singer_id: string | null;
    candidates: { singer_id: string; score: number }[];
  }[];
  receipt: Record<string, unknown>;
  binding?: { vocals_sha256?: string; cues_sha256?: string };
}

export interface HarmonySegmentSummary {
  start: number;
  end: number;
  root: number | null;
  quality: string;
  confidence: number;
  symbol?: string | null;
  bass?: number | null;
  pitches?: number[];
  reviewed?: boolean;
}

export interface Project {
  version: number;
  revision?: string;
  source_fingerprint?: string | null;
  title: string;
  language: string;
  video: string;
  audio: string;
  preview?: string;
  duration: number;
  key: number;
  cues: Cue[];
  stems?: Record<string, string>;
  separation_mode?: "all" | "none" | "male" | "female";
  separation_quality?: "standard" | "quality";
  transcription_model?: "turbo" | "small" | "large-v3";
  generator?: { name?: string; version?: string; model?: string; device?: string };
  inference?: { device: string; stages?: { model: string; backend: string }[] };
  reference?: LyricReference | null;
  lyrics_search?: { status: string; message?: string };
  singers?: Record<string, { display_name: string; color?: string }>;
  singer_identity?: SingerIdentityAnalysis;
  singer_analysis?: Record<string, unknown>;
  role_colors?: Partial<Record<LyricRole, string>>;
  singer_mode?: "off" | "gender" | "voices";
  subtitle_style?: LyricStyle;
  mix_settings?: MixSettings;
  practice_bookmarks?: PracticeBookmark[];
  harmony?: {
    analysis?: {
      duration: number;
      key?: { root: number; mode: "major" | "minor"; confidence: number; reviewed?: boolean } | null;
      segments: HarmonySegmentSummary[];
      structure?: Record<string, unknown> | null;
      structure_correction?: Record<string, unknown> | null;
    };
    binding?: { selector: string; fingerprint: string };
  };
  harmony_records?: Record<string, unknown>;
  alignment?: Record<string, unknown>;
}
// #endregion

// #region Studio State & Capabilities
export type LanguageCode = "auto" | "zh" | "ja" | "en" | "ko" | "fr" | "es" | "de" | "ru" | "it" | "pt" | "th";

export interface Settings {
  theme: "dark" | "light" | "system";
  default_mode: "all" | "none" | "male" | "female";
  default_key: number;
  lyrics_source: "online" | "transcribe" | "import" | "none";
  language: LanguageCode;
  model: "turbo" | "small" | "large-v3";
  singer_mode: "off" | "gender" | "voices";
  lyric_font_size: number;
  lyric_color: string;
  lyric_offset: number;
  show_next_line: boolean;
  auto_play_next: boolean;
}

export interface Job {
  id: string;
  title: string;
  status: "queued" | "running" | "review" | "completed" | "failed" | "cancelled";
  stage: string;
  created_at: number;
  error?: string;
  asset_id?: string;
  source_asset_id?: string;
  project_id?: string;
  operation?: string;
  retryable?: boolean;
}

export interface Asset {
  id: string;
  project_id?: string;
  source_asset_id?: string;
  source_revision?: string;
  title: string;
  kind: "video" | "project" | "bundle" | "audio";
  url?: string;
  created_at: number;
  duration?: number;
  language?: string;
  cue_count?: number;
  has_stems?: boolean;
  has_harmony?: boolean;
  readiness?: string[];
  todo?: Partial<Record<WorkspaceTask, number>>;
  production?: { format?: string; mix?: Partial<MixSettings> };
}

export interface StudioCapabilities {
  bilibili: boolean;
  dlna: boolean;
  lan?: boolean;
  online_lyrics?: boolean;
  ai?: {
    separation?: boolean;
    transcription?: boolean;
    alignment?: boolean;
    kana?: boolean;
  };
  output?: boolean;
  production?: boolean;
  packaged?: boolean;
}

export interface StudioState {
  queue?: SingingQueue;
  jobs: Job[];
  library: Asset[];
  settings: Settings;
  capabilities: StudioCapabilities;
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
  lyrics_source: "transcribe",
  language: "auto",
  model: "turbo",
  singer_mode: "gender",
  lyric_font_size: 48,
  lyric_color: "#8FB6C6",
  lyric_offset: 0,
  show_next_line: true,
  auto_play_next: true,
};
// #endregion

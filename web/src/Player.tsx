import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  Alert,
  Button,
  Chip,
  IconButton,
  MenuItem,
  Select,
  Slider,
  Stack,
  Tooltip,
  ToggleButton,
  ToggleButtonGroup,
  Typography,
  TextField,
} from "@mui/material";
import {
  Forward5Rounded,
  FullscreenExitRounded,
  FullscreenRounded,
  PauseRounded,
  PlayArrowRounded,
  Replay5Rounded,
  ReplayRounded,
  VolumeUpRounded,
} from "@mui/icons-material";
import { api, mediaUrl, trackAudioUrl } from "./api";
import { HARMONY_TIMELINE_COLOR, cueText, formatTime, isHarmonyCue, singerLabel, singerTimelineColor } from "./lyrics";
import PracticeBookmarks from "./features/studio/PracticeBookmarks";
import FullscreenControls from "./FullscreenControls";
import LyricOverlay from "./LyricOverlay";
import { createPitchBus, type PitchBus } from "./pitchAudio";
import TrackMixer, { type TrackRow } from "./TrackMixer";
import Waveform from "./Waveform";
import type { Asset, PlaybackClock, PracticeBookmark, Project, Settings } from "./types";
import {
  applyTrackPreset,
  effectiveTrackVolumes,
  exportSingerMix,
  exportTrackGains,
  practiceDelay,
  singerTracksForProject,
  syncTrackAudio,
  trackPresets,
  type TrackMixState,
} from "./trackAudio";
import { rememberSong, songContext } from "./workspace";

interface Stem { id: string; label: string; available: boolean }
interface TrackCatalog { key: string; stems: Stem[]; peaks: Record<string, number[]> }
const trackOrder = ["source", "instrumental", "male", "female", "harmony", "vocals", "processed", "drums", "bass", "guitar", "keys", "other"];
const trackColors: Record<string, string> = { source: "#607d8b", instrumental: "#4e9c83", male: "#78c8ff", female: "#ff91c3", harmony: "#b39ddb", vocals: "#c9a1ff", processed: "#d8a25e" };
const auditionTracks: TrackMixState[] = [{ id: "source", gain: 1, muted: false, solo: false }];

interface Props {
  asset: Asset;
  project?: Project | null;
  settings: Settings;
  seek?: { time: number; key: number };
  onTime?: (time: number) => void;
  onClock?: (clock: PlaybackClock) => void;
  onEnded?: () => void;
  compact?: boolean;
  splitMixer?: boolean;
  collapseMixer?: boolean;
  autoPlay?: boolean;
  suspended?: boolean;
  keyboardEnabled?: boolean;
  mixResetKey?: number;
  initialTime?: number;
  initialRate?: number;
  mixRecipe?: { key?: number; tempo?: number; gains: Record<string, number>; singer_gains?: Record<string, number>; singer_solo?: string[] };
  onTrackMixChange?: (gains: Record<string, number>, singerGains: Record<string, number>, singerSolo: string[]) => void;
  onRateChange?: (rate: number) => void;
  onSavePractice?: (bookmarks: PracticeBookmark[]) => Promise<void>;
  onPreparePreset?: (ids: string[], label: string) => void;
  initialStems?: Stem[];
}

// Resolve the familiar playback keys while leaving focused text/form controls to the browser.
export function playbackShortcut(event: KeyboardEvent): -5 | -1 | 1 | 5 | "toggle" | null {
  if (event.defaultPrevented || event.altKey || event.ctrlKey || event.metaKey || event.isComposing)
    return null;
  const target = event.target as Element | null;
  if (target?.closest?.('input, textarea, select, button:not([data-playback-passthrough]), a, summary, [contenteditable], [role="slider"], [role="dialog"], [role="listbox"], [role="menu"]'))
    return null;
  if (event.key === "ArrowLeft") return event.shiftKey ? -1 : -5;
  if (event.key === "ArrowRight") return event.shiftKey ? 1 : 5;
  if (event.shiftKey) return null;
  if ((event.key === " " || event.key === "Spacebar") && !event.repeat) return "toggle";
  return null;
}

// Keep the alternate audio track on the same playback clock after a seek.
export function seekPlayback(media: HTMLVideoElement, audio: HTMLAudioElement | null, seconds: number) {
  const position = Math.max(0, Math.min(media.currentTime + seconds, Number.isFinite(media.duration) ? media.duration : media.currentTime));
  media.currentTime = position;
  if (audio) audio.currentTime = position;
  return position;
}

// Release HTTP/1.1 media stream sockets from paused or detaching media elements.
export function releaseMediaSockets(
  elements: Iterable<HTMLMediaElement | null | undefined>,
  gainNodes?: Map<HTMLMediaElement, unknown>,
) {
  for (const media of elements) {
    if (!media) continue;
    media.pause();
    media.removeAttribute("src");
    media.load();
  }
  gainNodes?.clear();
}

// A single media clock drives video and lyrics; the host muxes the backing track.
export default function Player({
  asset,
  project,
  settings,
  seek,
  onTime,
  onClock,
  onEnded,
  compact,
  splitMixer = false,
  collapseMixer = false,
  autoPlay,
  suspended,
  keyboardEnabled = true,
  mixResetKey = 0,
  initialTime,
  initialRate,
  mixRecipe,
  onTrackMixChange,
  onRateChange,
  onSavePractice,
  onPreparePreset,
  initialStems,
}: Props) {
  const video = useRef<HTMLVideoElement>(null);
  const restoreTime = useRef(initialTime ?? songContext(asset.id).time);
  const pitchBus = useRef<PitchBus | null>(null);
  const gainNodes = useRef(new Map<HTMLMediaElement, GainNode>());
  const effectiveKey = asset.kind === "project" ? (mixRecipe?.key ?? project?.mix_settings?.key ?? project?.key ?? 0) : 0;
  const connectElement = (media: HTMLMediaElement | null, bus: PitchBus) => {
    if (!media || gainNodes.current.has(media)) return;
    try {
      const source = bus.context.createMediaElementSource(media);
      const gain = bus.context.createGain();
      source.connect(gain).connect(bus.input);
      gainNodes.current.set(media, gain);
    } catch {
      /* Element already captured or unsupported in test environment. */
    }
  };
  const prepareMixAudio = (allowCreate = true) => {
    if (!mixRecipe && effectiveKey === 0 && !pitchBus.current) return;
    let bus = pitchBus.current;
    if (!bus) {
      if (!allowCreate) return;
      bus = createPitchBus(effectiveKey);
      pitchBus.current = bus;
    }
    if (!bus) return;
    bus.setSemitones(effectiveKey);
    for (const audio of Object.values(trackElements.current)) {
      connectElement(audio, bus);
    }
    if (effectiveKey !== 0) {
      connectElement(video.current, bus);
      connectElement(audition.current, bus);
    }
    if (allowCreate) {
      void bus.resume().catch(() => setError("请再次点击播放，允许混音试听。"));
    }
  };
  const gainWriter = (audio: HTMLAudioElement, gain: number) => {
    const node = gainNodes.current.get(audio);
    if (node) { audio.volume = 1; node.gain.value = gain; }
    else audio.volume = Math.min(1, gain);
  };
  const stage = useRef<HTMLDivElement>(null);
  const [fullscreen, setFullscreen] = useState(false);
  useEffect(() => {
    const update = () => setFullscreen(document.fullscreenElement === stage.current);
    document.addEventListener("fullscreenchange", update);
    return () => document.removeEventListener("fullscreenchange", update);
  }, []);
  const [playing, setPlaying] = useState(false);
  const [time, setTime] = useState(restoreTime.current);
  const [duration, setDuration] = useState(project?.duration || 0);
  const [volume, setVolume] = useState(0.8);
  const [rate, setRate] = useState(
    initialRate ?? mixRecipe?.tempo ?? songContext(asset.id).rate ?? project?.mix_settings?.tempo ?? 1,
  );
  useEffect(() => {
    if (mixRecipe?.tempo !== undefined && Number.isFinite(mixRecipe.tempo)) {
      setRate(mixRecipe.tempo);
      rememberSong(asset.id, { rate: mixRecipe.tempo }, true);
    }
  }, [mixRecipe?.tempo]);
  useEffect(() => {
    if (initialRate !== undefined) setRate(initialRate);
  }, [initialRate]);
  useEffect(() => { onClock?.({ time, playing, rate }); }, [time, playing, rate]);
  const [error, setError] = useState("");
  const [original, setOriginal] = useState(false);
  const mediaKey = `${asset.id}-${project?.preview || ""}`;
  const canSwitchTrack = asset.kind === "project" && !!project && project.separation_mode !== "none";
  const trackKey = `${asset.id}:${JSON.stringify(project?.stems || {})}`;
  const [catalog, setCatalog] = useState<TrackCatalog>();
  const [trackSelection, setTrackSelection] = useState<{ key: string; tracks: TrackMixState[]; recipeKey?: string }>();
  const [unplayable, setUnplayable] = useState<{ key: string; ids: string[] }>();
  const failedIds = new Set(unplayable?.key === trackKey ? unplayable.ids : []);
  const stems = catalog?.key === trackKey ? catalog.stems.map(stem => ({ ...stem, available: stem.available && !failedIds.has(stem.id) })) : [];
  const singerTracks = useMemo(() => singerTracksForProject(project),
    [project?.cues, project?.mix_settings, project?.stems, project?.singer_analysis?.stem_by_singer]);
  const recipeKey = mixRecipe ? JSON.stringify({ gains: mixRecipe.gains, singer_gains: mixRecipe.singer_gains || {}, singer_solo: mixRecipe.singer_solo || [] }) : "";
  const tracks = useMemo(() => {
    if (trackSelection?.key !== trackKey) return [];
    const parents = trackSelection.tracks.filter(track => !track.parentId).map(track => ({ ...track,
      unassignedSegments: project?.cues.filter(cue => cue.role === "duet" || cue.role === track.id && !cue.singer_id)
        .map(cue => ({ start: cue.start, end: cue.end })),
    }));
    const hasSelection = !!mixRecipe && trackSelection.recipeKey === recipeKey;
    const selectedParents = mixRecipe && !hasSelection ? parents.map(track => ({ ...track, gain: mixRecipe.gains[track.id] === undefined ? track.gain : 10 ** (mixRecipe.gains[track.id] / 20), muted: mixRecipe.gains[track.id] === undefined || !stems.some(stem => stem.id === track.id && stem.available), solo: false })) : parents;
    return [...selectedParents, ...singerTracks.map(singer => {
      const saved = trackSelection.tracks.find(track => track.id === singer.id);
      const unavailable = !stems.some(stem => stem.id === singer.parentId && stem.available);
      return { ...singer, gain: mixRecipe && !hasSelection ? mixRecipe.singer_gains?.[singer.singerId!] ?? 1 : saved?.gain ?? 1, muted: unavailable || ((!mixRecipe || hasSelection) && (saved?.muted ?? false)), solo: !unavailable && (mixRecipe && !hasSelection ? !!mixRecipe.singer_solo?.includes(singer.singerId!) : saved?.solo ?? false) };
    })];
  }, [trackSelection, trackKey, singerTracks, project?.cues, catalog, unplayable, mixRecipe, recipeKey]);
  const mixerReady = !!project && stems.some(stem => stem.available) && tracks.length > 0;
  const trackElements = useRef<Record<string, HTMLAudioElement | null>>({});
  const trackRefs = useRef<Record<string, (node: HTMLAudioElement | null) => void>>({});
  const trackRef = (id: string) =>
    trackRefs.current[id] ??
    (trackRefs.current[id] = (node) => {
      const prev = trackElements.current[id];
      if (!node && prev) {
        releaseMediaSockets([prev]);
        gainNodes.current.delete(prev);
      }
      trackElements.current[id] = node;
    });
  const audition = useRef<HTMLAudioElement>(null);
  const videoRef = useCallback((node: HTMLVideoElement | null) => {
    if (!node && video.current) {
      releaseMediaSockets([video.current]);
      gainNodes.current.delete(video.current);
    }
    video.current = node;
  }, []);
  const auditionRef = useCallback((node: HTMLAudioElement | null) => {
    if (!node && audition.current) {
      releaseMediaSockets([audition.current]);
      gainNodes.current.delete(audition.current);
    }
    audition.current = node;
  }, []);
  const initialPractice = useRef(songContext(asset.id).practice);
  const [loopA, setLoopA] = useState<number | null>(initialPractice.current?.a ?? null);
  const [loopB, setLoopB] = useState<number | null>(initialPractice.current?.b ?? null);
  const clock = useRef<PlaybackClock>({ time: 0, playing: false, rate: 1 });
  clock.current = { time, playing, rate };
  useEffect(() => { rememberSong(asset.id, { time, rate }); }, [asset.id, time, rate]);
  const practiceTimer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);
  const practiceToken = useRef(0);
  const practiceRun = useRef<{ bookmark: PracticeBookmark; remaining: number } | undefined>(undefined);
  const practiceAudio = useRef<AudioContext | null>(null);
  const [practiceStatus, setPracticeStatus] = useState("");
  const [practiceName, setPracticeName] = useState(initialPractice.current?.name || "");
  const [repeats, setRepeats] = useState(initialPractice.current?.repeats ?? 3), [countIn, setCountIn] = useState(initialPractice.current?.countIn ?? 4), [bpm, setBpm] = useState(initialPractice.current?.bpm ?? 120), [rest, setRest] = useState(initialPractice.current?.rest ?? 1);
  useEffect(() => { rememberSong(asset.id, { practice: { a: loopA, b: loopB, name: practiceName, repeats, countIn, bpm, rest } }, true); }, [loopA, loopB, practiceName, repeats, countIn, bpm, rest]);
  const stopPractice = () => {
    practiceToken.current++; clearTimeout(practiceTimer.current); practiceRun.current = undefined;
    void practiceAudio.current?.close(); practiceAudio.current = null; setPracticeStatus("");
  };
  const playPracticeRound = (first: boolean) => {
    const run = practiceRun.current, media = video.current;
    if (!run || !media) return;
    const token = practiceToken.current, bookmark = run.bookmark;
    media.pause(); seekTo(bookmark.start + settings.lyric_offset, true); setRate(bookmark.rate); media.playbackRate = bookmark.rate;
    const delay = practiceDelay(bookmark, first);
    setPracticeStatus(`剩余 ${run.remaining} 次 · ${delay ? "休息 / 预备拍" : "练习中"}`);
    if (bookmark.count_in) {
      const context = new AudioContext(); practiceAudio.current = context;
      void context.resume().then(() => {
        if (token !== practiceToken.current) return;
        for (let beat = 0; beat < bookmark.count_in; beat++) {
          const oscillator = context.createOscillator(), gain = context.createGain();
          const start = context.currentTime + (first ? 0 : bookmark.rest) + beat * 60 / bookmark.bpm / bookmark.rate;
          oscillator.frequency.value = beat === 0 ? 1000 : 700; gain.gain.setValueAtTime(.15, start); gain.gain.exponentialRampToValueAtTime(.001, start + .08);
          oscillator.connect(gain).connect(context.destination); oscillator.start(start); oscillator.stop(start + .09);
        }
      }).catch(() => { stopPractice(); setError("浏览器尚未允许预备拍，请再次点击练习。"); });
    }
    practiceTimer.current = setTimeout(() => {
      if (token !== practiceToken.current) return;
      prepareMixAudio(); void practiceAudio.current?.close(); practiceAudio.current = null;
      setPracticeStatus(`练习中 · 剩余 ${run.remaining} 次`);
      void media.play().catch(() => { stopPractice(); setError("请再次点击播放，允许浏览器播放音频。"); });
    }, delay * 1000);
  };
  const finishPracticeRound = () => {
    const run = practiceRun.current; if (!run) return;
    video.current?.pause();
    if (--run.remaining > 0) playPracticeRound(false);
    else { stopPractice(); setPracticeStatus("练习完成"); }
  };
  const startPractice = (bookmark: PracticeBookmark) => {
    if (bookmark.start + settings.lyric_offset < 0 || bookmark.end + settings.lyric_offset > duration || bookmark.start >= bookmark.end || !Number.isInteger(bookmark.repeats) || bookmark.repeats < 1 || bookmark.repeats > 100) { setError("练习区间、次数或歌词偏移超出音轨范围。"); return; }
    try { practiceDelay(bookmark, true); } catch (cause) { setError((cause as Error).message); return; }
    stopPractice(); setLoopA(bookmark.start + settings.lyric_offset); setLoopB(bookmark.end + settings.lyric_offset);
    practiceRun.current = { bookmark, remaining: bookmark.repeats }; playPracticeRound(true);
  };
  const seekTo = (position: number, fromPractice = false) => {
    if (!fromPractice) stopPractice();
    const media = video.current;
    if (!media) return;
    if (!Number.isFinite(media.duration)) { restoreTime.current = position; return; }
    const next = seekPlayback(media, audition.current, position - media.currentTime);
    if (mixerReady) syncTrackAudio(media, trackElements.current, tracks, volume, { forceSeek: true, ...(mixRecipe || pitchBus.current ? { setVolume: gainWriter } : {}) });
    setTime(next);
    onTime?.(next);
  };
  useEffect(() => {
    if (!suspended) return;
    stopPractice();
    const media = video.current;
    if (media && Number.isFinite(media.currentTime) && media.currentTime > 0) {
      restoreTime.current = media.currentTime;
    }
    // NOTE: Release HTTP/1.1 media sockets while hidden so active players never stall.
    releaseMediaSockets([media, audition.current, ...Object.values(trackElements.current)]);
    setPlaying(false);
  }, [suspended, mediaKey]);
  useEffect(
    () => () => {
      practiceToken.current++;
      clearTimeout(practiceTimer.current);
      void practiceAudio.current?.close();
      void pitchBus.current?.close();
      pitchBus.current = null;
      gainNodes.current.clear();
      rememberSong(asset.id, clock.current, true);
    },
    [asset.id],
  );

  useEffect(() => {
    pitchBus.current?.setSemitones(effectiveKey);
    if (playing && (mixRecipe || effectiveKey !== 0)) {
      prepareMixAudio(true);
    }
  }, [effectiveKey, playing]);

  useEffect(() => {
    if (suspended || !project || asset.kind !== "project") return;
    let active = true;
    const applyStemList = (rawStems: Stem[]) => {
      if (!active) return;
      const sorted = [...rawStems].sort((a, b) => trackOrder.indexOf(a.id) - trackOrder.indexOf(b.id));
      const available = sorted.filter((stem) => stem.available);
      const selected =
        available.find((stem) => stem.id === "instrumental") ||
        available.find((stem) => stem.id === "source") ||
        available.find((stem) => stem.id === "processed") ||
        available[0];
      setOriginal(false);
      setCatalog({ key: trackKey, stems: sorted, peaks: {} });
      const recipe = project.mix_settings;
      setTrackSelection({
        key: trackKey,
        tracks: [
          ...sorted.map((stem) => ({
            id: stem.id,
            gain: recipe?.gains?.[stem.id] !== undefined ? Math.min(1, 10 ** (recipe.gains[stem.id] / 20)) : 1,
            muted: !stem.available || (recipe?.gains ? recipe.gains[stem.id] === undefined : stem.id !== selected?.id),
            solo: false,
          })),
          ...singerTracksForProject(project).map((singer) => ({
            ...singer,
            gain: recipe?.singer_gains?.[singer.singerId!] ?? 1,
            solo: !!recipe?.singer_solo?.includes(singer.singerId!),
          })),
        ],
      });
      for (const stem of available) {
        void api<{ peaks: number[] }>(`/assets/${asset.id}/tracks/${stem.id}/waveform?bins=800`)
          .then((wave) => {
            if (active) {
              setCatalog((previous) =>
                previous?.key === trackKey ? { ...previous, peaks: { ...previous.peaks, [stem.id]: wave.peaks } } : previous,
              );
            }
          })
          .catch(() => {});
      }
    };
    if (initialStems) {
      applyStemList(initialStems);
      return () => {
        active = false;
      };
    }
    void api<{ stems: Stem[] }>(`/assets/${asset.id}/production`)
      .then((result) => applyStemList(result.stems))
      .catch(() => {
        if (active) setCatalog({ key: trackKey, stems: [], peaks: {} });
      });
    return () => {
      active = false;
    };
  }, [trackKey, !!project, mixResetKey, suspended]);

  useEffect(() => {
    setTime(restoreTime.current);
    setPlaying(false);
    setError("");
    setOriginal(false);
    const context = songContext(asset.id);
    restoreTime.current = initialTime ?? context.time;
    setLoopA(context.practice?.a ?? null);
    setLoopB(context.practice?.b ?? null);
    setDuration(project?.duration || 0);
  }, [mediaKey]);

  useEffect(() => {
    if (project?.duration && !Number.isFinite(video.current?.duration)) {
      setDuration(project.duration);
    }
  }, [project?.duration]);

  useEffect(() => {
    if (seek) seekTo(seek.time);
  }, [seek]);

  useEffect(() => {
    const media = video.current;
    const audio = audition.current;
    if (!media) return;
    media.playbackRate = rate;
    const videoNode = gainNodes.current.get(media);
    if (videoNode) {
      media.muted = false;
      media.volume = 1;
      videoNode.gain.value = original || mixerReady ? 0 : volume;
    } else {
      media.volume = volume;
      media.muted = original || mixerReady;
    }
    if (audio) {
      audio.playbackRate = rate;
      const auditionNode = gainNodes.current.get(audio);
      if (auditionNode) {
        audio.volume = 1;
        auditionNode.gain.value = !mixerReady && original ? volume : 0;
      } else {
        audio.volume = volume;
      }
    }
  }, [volume, rate, original, mixerReady, mediaKey, effectiveKey, playing]);

  useEffect(() => {
    const media = video.current;
    if (!media) return;
    let frame = 0;
    let lastReported = -1;
    const tick = () => {
      if (loopA !== null && loopB !== null && media.currentTime >= loopB) {
        if (practiceRun.current) { finishPracticeRound(); return; }
        seekTo(loopA);
      }
      setTime(media.currentTime);
      if (onTime && Math.abs(media.currentTime - lastReported) >= 0.1) {
        lastReported = media.currentTime;
        onTime(media.currentTime);
      }
      if (mixerReady) syncTrackAudio(media, trackElements.current, tracks, volume,
        { ...(mixRecipe || pitchBus.current ? { setVolume: gainWriter } : {}), onError: id => setError(`${stems.find(stem => stem.id === id)?.label || id}音轨未能开始播放；请暂停后重播或重新启用该轨。`) });
      const audio = audition.current;
      if (original && audio) syncTrackAudio(media, { source: audio }, auditionTracks, volume,
        gainNodes.current.has(audio) ? { setVolume: gainWriter } : {});
      frame = requestAnimationFrame(tick);
    };
    if (playing) frame = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(frame);
  }, [playing, original, onTime, loopA, loopB, mediaKey, mixerReady, tracks, volume]);

  useEffect(() => {
    if (pitchBus.current) prepareMixAudio(false);
    for (const [id, audio] of Object.entries(trackElements.current)) {
      if (!audio) continue;
      if ((suspended || (audible[id] || 0) <= 0) && audio.hasAttribute("src")) {
        audio.pause();
        audio.removeAttribute("src");
        audio.load();
      }
    }
    if (!suspended && mixerReady && video.current) syncTrackAudio(video.current, trackElements.current, tracks, volume,
      { ...(mixRecipe || pitchBus.current ? { setVolume: gainWriter } : {}), onError: id => setError(`${stems.find(stem => stem.id === id)?.label || id}音轨未能开始播放；请暂停后重播或重新启用该轨。`) });
  }, [suspended, mixerReady, tracks, volume, rate, playing]);

  useEffect(() => {
    const media = video.current;
    const audio = audition.current;
    if (!media || !audio) return;
    audio.currentTime = media.currentTime;
    if (playing && original && !mixerReady)
      audio.play().catch(() => {
        setOriginal(false);
        setError("原声试听无法播放，请重新点击播放。");
      });
    else audio.pause();
  }, [playing, original, mixerReady, mediaKey]);

  const toggle = () => {
    if (!video.current) return;
    stopPractice(); prepareMixAudio();
    if (video.current.paused)
      video.current
        .play()
        .catch(() => setError("浏览器尚未允许播放，请再次点击播放按钮。"));
    else video.current.pause();
  };

  const applyTracks = (updated: TrackMixState[]) => {
    if (mixRecipe && onTrackMixChange) {
      const { singerGains, singerSolo } = exportSingerMix(updated);
      const gains = exportTrackGains(updated, stems.filter(stem => stem.available).map(stem => stem.id));
      setTrackSelection({ key: trackKey, tracks: updated, recipeKey: JSON.stringify({ gains, singer_gains: singerGains, singer_solo: singerSolo }) });
      onTrackMixChange(gains, singerGains, singerSolo);
    } else setTrackSelection({ key: trackKey, tracks: updated });
  };
  const setTrack = (id: string, update: (track: TrackMixState) => TrackMixState) => {
    const existing = tracks.find(track => track.id === id); if (!existing) return;
    const changed = update(existing);
    let updated = tracks.map(track => track.id === id ? changed : track);
    if (changed.parentId && changed.solo) updated = updated.map(track => track.id === changed.parentId ? { ...track, muted: false, solo: false } : track);
    applyTracks(updated);
  };
  const disableFailedTrack = (id: string, label: string) => {
    const remaining = stems.filter(stem => stem.available && stem.id !== id);
    setUnplayable(previous => previous?.key === trackKey
      ? { key: trackKey, ids: [...new Set([...previous.ids, id])] } : { key: trackKey, ids: [id] });
    setTrackSelection(previous => {
      if (previous?.key !== trackKey) return previous;
      let updated = previous.tracks.map(track => track.id === id || track.parentId === id ? { ...track, muted: true, solo: false } : track);
      if (!Object.entries(effectiveTrackVolumes(updated, 1)).some(([trackId, level]) => level > 0 && remaining.some(stem => stem.id === trackId))) {
        const fallback = remaining.find(stem => stem.id === "instrumental") || remaining.find(stem => stem.id === "source") || remaining.find(stem => stem.id === "processed") || remaining[0];
        if (fallback) updated = updated.map(track => ({ ...track, muted: track.parentId ? track.muted : track.id !== fallback.id, solo: false }));
      }
      return { ...previous, tracks: updated };
    });
    setError(remaining.length ? `${label}音轨无法读取，已切换到其他可用音轨。` : `${label}音轨无法读取，已回退工程预览音频。`);
  };
  const usePreset = (ids: string[]) => applyTracks(ids.length === 1 && (ids[0] === "source" || ids[0] === "instrumental")
    ? applyTrackPreset(tracks, ids[0] === "source" ? "original" : "instrumental")
    : tracks.map(track => ({ ...track, muted: track.parentId ? track.muted : !ids.includes(track.id), solo: false })));
  const audible = mixerReady ? effectiveTrackVolumes(tracks, 1) : {};
  const audibleIds = stems.filter(stem => stem.available && audible[stem.id] > 0).map(stem => stem.id);
  const mixLabel = !audibleIds.length ? "全部静音" : audibleIds.length === 1 && audibleIds[0] === "source" ? "原声"
    : audibleIds.length === 1 && audibleIds[0] === "instrumental" ? "伴奏"
    : audibleIds.length === 2 && audibleIds.includes("instrumental") && audibleIds.includes("harmony") ? "带和声伴奏"
    : "分轨混音";
  const tuningBadge = [
    effectiveKey !== 0 ? `${effectiveKey > 0 ? "+" : ""}${effectiveKey} 半音` : "",
    Math.abs(rate - 1) >= 0.01 ? `${Number(rate.toFixed(2))}×` : "",
  ].filter(Boolean).join(" · ");
  const trackRows: TrackRow[] = stems.filter(stem => stem.available || ["source", "instrumental", "male", "female", "harmony"].includes(stem.id)).map(stem => {
    const state = tracks.find(track => track.id === stem.id);
    const children = tracks.filter(track => track.parentId === stem.id);
    const singerIds = children.length ? new Set(children.map(child => child.singerId)) : null;
    const segments = singerIds && project
      ? project.cues.filter(cue => !isHarmonyCue(cue) && (cue.singer_id && singerIds.has(cue.singer_id) || cue.role === "duet")).map(cue => ({ start: cue.start, end: cue.end,
          label: singerLabel(cue, project), color: singerTimelineColor(cue, project) }))
      : stem.id === "harmony" && project?.cues.some(isHarmonyCue)
        ? project.cues.filter(isHarmonyCue).map(cue => ({ start: cue.start, end: cue.end, label: `和声 · ${cueText(cue)}`, color: HARMONY_TIMELINE_COLOR }))
        : undefined;
    return { id: stem.id, label: stem.label, color: trackColors[stem.id] || "#9aadc1", available: stem.available,
      unavailableReason: failedIds.has(stem.id) ? "读取失败" : undefined,
      peaks: catalog?.key === trackKey ? catalog.peaks[stem.id] : undefined, segments,
      muted: state?.muted ?? true, solo: state?.solo ?? false, gain: state?.gain ?? 1,
      children: children.map(singer => {
        const cue = project?.cues.find(item => item.singer_id === singer.singerId);
        const label = cue && project ? singerLabel(cue, project) : singer.singerId!;
        const color = cue && project ? singerTimelineColor(cue, project) : trackColors[stem.id];
        const peaks = catalog?.key === trackKey ? catalog.peaks[stem.id] : undefined;
        return { id: singer.id, label, color, available: stem.available, unavailableReason: failedIds.has(stem.id) ? "读取失败" : undefined,
          peaks, segments: singer.segments?.map(segment => ({ ...segment, label, color })),
          muted: singer.muted, solo: singer.solo, gain: singer.gain };
      }),
    };
  });

  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if (suspended || !keyboardEnabled || !video.current) return;
      const shortcut = playbackShortcut(event);
      if (shortcut === null) return;
      event.preventDefault();
      if (shortcut === "toggle") toggle();
      else {
        seekTo(video.current.currentTime + shortcut);
      }
    };
    const onKeyUp = (event: KeyboardEvent) => {
      if (suspended || !keyboardEnabled) return;
      if (event.key !== " " && event.key !== "Spacebar") return;
      const target = event.target as Element | null;
      if (target?.closest?.("button[data-playback-passthrough]")) {
        event.preventDefault();
      }
    };
    window.addEventListener("keydown", onKeyDown, true);
    window.addEventListener("keyup", onKeyUp, true);
    return () => {
      window.removeEventListener("keydown", onKeyDown, true);
      window.removeEventListener("keyup", onKeyUp, true);
    };
  }, [mediaKey, suspended, keyboardEnabled, onTime, mixerReady, tracks, volume]);

  const mixerControls = mixerReady && <>
      <TrackMixer key={trackKey} maxGain={mixRecipe ? 10 ** (12 / 20) : 1} tracks={trackRows} time={time} duration={duration} onSeek={seekTo}
        onToggleMute={id => setTrack(id, track => ({ ...track, muted: !track.muted, solo: track.muted ? track.solo : false }))}
        onToggleSolo={id => setTrack(id, track => ({ ...track, solo: !track.solo, muted: false }))}
        onGainChange={(id, gain) => setTrack(id, track => ({ ...track, gain }))} />
      {audibleIds.length > 1 && audibleIds.some(id => ["source", "processed", "vocals"].includes(id)) &&
        <Typography variant="caption" color="warning.main">原声、当前混音或完整人声与其他轨道可能重复叠加，请试听检查音量。</Typography>}
      {singerTracks.length > 0 && <Typography variant="caption" color="text.secondary">展开男声或女声可调整角色片段。控制按歌词时间作用于性别声轨；同时演唱的同声部共享音频，重叠时采用较高音量。</Typography>}
  </>;

  const extraControls = <>
    {mixerReady && <>
      <Stack direction="row" sx={{ gap: 1, flexWrap: "wrap", my: 1 }}>
        {trackPresets.map(preset => {
          const missing = preset.ids.some(id => !stems.some(stem => stem.id === id && stem.available));
          const canPrepare = !!onPreparePreset && preset.ids.every(id => ["instrumental", "harmony", "female", "male", "vocals"].includes(id));
          return <Button key={preset.label} size="small" disabled={missing && !canPrepare} onClick={() => missing ? onPreparePreset?.(preset.ids, preset.label) : usePreset(preset.ids)}>{missing && canPrepare ? "准备" : ""}{preset.label}</Button>;
        })}
      </Stack>
      {collapseMixer ? (
        <details className="stage-mixer">
          <summary>分轨音量与独听</summary>
          {mixerControls}
        </details>
      ) : mixerControls}
    </>}
    {onSavePractice && project && (
      <Stack spacing={1} sx={{ mt: 1.25 }}>
        <Stack direction="row" sx={{ gap: 1, flexWrap: "wrap", alignItems: "center" }}>
          <Button size="small" variant="outlined" onClick={() => { stopPractice(); setPracticeName(""); setLoopA(time); setLoopB(null); }}>
            设 A 起点{loopA === null ? "" : ` (${formatTime(loopA)})`}
          </Button>
          <Button size="small" variant="outlined" disabled={loopA === null || time <= loopA + 0.15} onClick={() => setLoopB(time)}>
            设 B 终点{loopB === null ? "" : ` (${formatTime(loopB)})`}
          </Button>
          {(loopA !== null || Boolean(practiceStatus)) && (
            <Button size="small" onClick={() => { stopPractice(); video.current?.pause(); setLoopA(null); setLoopB(null); }}>
              清除循环
            </Button>
          )}
          {loopA !== null && loopB !== null && <Chip size="small" label="A–B 循环跟唱中" color="secondary" />}
          {practiceStatus && <Chip size="small" variant="outlined" label={practiceStatus} />}
        </Stack>

        <PracticeBookmarks
          items={project.practice_bookmarks || []}
          duration={project.duration}
          loop={loopA !== null && loopB !== null ? {
            id: "", name: practiceName, start: loopA - settings.lyric_offset, end: loopB - settings.lyric_offset,
            rate, repeats, count_in: countIn, bpm, rest,
          } : undefined}
          onPlay={(bookmark) => {
            setPracticeName(bookmark.name);
            setRepeats(bookmark.repeats);
            setCountIn(bookmark.count_in);
            setBpm(bookmark.bpm);
            setRest(bookmark.rest);
            startPractice(bookmark);
          }}
          onSave={onSavePractice}
        />

        {project && (
          <details className="practice-controls">
            <summary>按句练唱与预备拍</summary>
            <Stack spacing={1.5} sx={{ mt: 1.5 }}>
              <Stack direction="row" sx={{ gap: 1, flexWrap: "wrap" }}>
                <TextField size="small" type="number" label="重复次数" value={repeats} onChange={(e) => setRepeats(Number(e.target.value))} sx={{ width: 105 }} />
                <TextField size="small" type="number" label="预备拍数" value={countIn} onChange={(e) => setCountIn(Number(e.target.value))} sx={{ width: 105 }} />
                <TextField size="small" type="number" label="预备拍 BPM" value={bpm} onChange={(e) => setBpm(Number(e.target.value))} sx={{ width: 120 }} />
                <TextField size="small" type="number" label="间隔休息(秒)" value={rest} onChange={(e) => setRest(Number(e.target.value))} sx={{ width: 130 }} />
              </Stack>
              {project.cues.length > 0 && (
                <div>
                  <Typography variant="caption" color="text.secondary" sx={{ display: "block", mb: 0.5 }}>
                    点击任意一句歌词即可单句循环跟唱：
                  </Typography>
                  <div className="practice-cues">
                    {project.cues.map((cue, index) => (
                      <Button
                        key={index}
                        size="small"
                        onClick={() =>
                          startPractice({
                            id: "current",
                            name: cue.tokens.map((t) => t.text).join(""),
                            start: cue.start,
                            end: cue.end,
                            rate,
                            repeats,
                            count_in: countIn,
                            bpm,
                            rest,
                          })
                        }
                      >
                        {formatTime(cue.start)} · {cue.tokens.map((t) => t.text).join("")}
                      </Button>
                    ))}
                  </div>
                </div>
              )}
            </Stack>
          </details>
        )}
      </Stack>
    )}
    {error && <Alert severity="warning" sx={{ mt: 1 }} onClose={() => setError("")}>{error}</Alert>}
  </>;

  return (
    <>
    <div className={`player ${compact ? "player-compact" : ""}`}>
      <div className="video-stage" ref={stage}>
        <video
          key={mediaKey}
          ref={videoRef}
          src={suspended ? undefined : mediaUrl(asset.id, false, project?.preview)}
          playsInline
          aria-keyshortcuts="ArrowLeft ArrowRight Space"
          autoPlay={autoPlay}
          onPlay={() => {
            if (suspended) video.current?.pause();
            else setPlaying(true);
          }}
          onPause={() => setPlaying(false)}
          onLoadedMetadata={(event) => {
            setDuration(event.currentTarget.duration);
            event.currentTarget.playbackRate = rate;
            const videoNode = gainNodes.current.get(event.currentTarget);
            if (videoNode) {
              event.currentTarget.muted = false;
              event.currentTarget.volume = 1;
              videoNode.gain.value = original || mixerReady ? 0 : volume;
            } else {
              event.currentTarget.volume = volume;
              event.currentTarget.muted = original || mixerReady;
            }
            seekTo(Math.min(restoreTime.current, event.currentTarget.duration), true);
          }}
          onTimeUpdate={(event) => {
            setTime(event.currentTarget.currentTime);
            onTime?.(event.currentTarget.currentTime);
          }}
          onEnded={() => {
            if (practiceRun.current) { finishPracticeRound(); return; }
            if (loopA !== null && loopB !== null && video.current) {
              seekTo(loopA);
              void video.current.play().catch(() => setError("请点击播放继续循环。"));
              return;
            }
            setPlaying(false);
            onEnded?.();
          }}
          onError={() => {
            if (!suspended) {
              setError(
                "媒体暂时无法播放。生成预览可能需要一点时间；也请检查浏览器是否支持该视频。",
              );
            }
          }}
          onClick={toggle}
        />
        {asset.kind === "project" && project && !mixerReady && (
          <audio
            ref={auditionRef}
            src={suspended ? undefined : mediaUrl(asset.id, true)}
            preload="none"
            onError={() => {
              setOriginal(false);
              setError("原声试听不可用。");
            }}
          />
        )}
        {!suspended && mixerReady && stems.filter(stem => stem.available).map(stem => {
          const active = (audible[stem.id] || 0) > 0;
          return <audio key={stem.id}
            ref={trackRef(stem.id)}
            src={active ? trackAudioUrl(asset.id, stem.id) : undefined}
            preload={active ? "metadata" : "none"}
            onLoadedMetadata={() => {
              if (pitchBus.current) prepareMixAudio(false);
              if (video.current) syncTrackAudio(video.current, trackElements.current, tracks, volume, { ...(mixRecipe || pitchBus.current ? { setVolume: gainWriter } : {}) });
            }}
            onError={() => { if (active) disableFailedTrack(stem.id, stem.label); }} />;
        })}
        <div className="stage-top">
          <Chip size="small" label={project ? mixerReady ? mixLabel : original || !canSwitchTrack ? "原声" : "伴奏" : "播放中"} />
          {tuningBadge && <Chip size="small" label={tuningBadge} />}
          <span className="stage-title">{asset.title}</span>
        </div>
        {!playing && time === 0 && (
          <button data-playback-passthrough="" className="stage-play" onClick={toggle} aria-label="播放歌曲">
            <PlayArrowRounded sx={{ fontSize: 46 }} />
          </button>
        )}
        {project && <LyricOverlay project={project} settings={settings} time={time} />}
        {fullscreen && (
          <FullscreenControls project={project} offset={settings.lyric_offset} time={time} duration={duration}
            playing={playing} volume={volume} onToggle={toggle} onSeek={seekTo} onVolume={setVolume} />
        )}
        <Tooltip title={fullscreen ? "退出全屏" : "全屏欢唱"}>
          <IconButton
            data-playback-passthrough=""
            className="fullscreen"
            aria-label={fullscreen ? "退出全屏" : "全屏欢唱"}
            onClick={() => {
              if (document.fullscreenElement && document.exitFullscreen)
                document
                  .exitFullscreen()
                  .catch(() => setError("无法退出全屏。"));
              else if (stage.current?.requestFullscreen)
                stage.current
                  .requestFullscreen()
                  .catch(() =>
                    setError("当前浏览器不支持页面全屏，可横屏播放。"),
                  );
              else setError("当前浏览器不支持页面全屏，可横屏播放。");
            }}
          >
            {fullscreen ? <FullscreenExitRounded /> : <FullscreenRounded />}
          </IconButton>
        </Tooltip>
      </div>
      <div className="player-controls">
        {compact && asset.kind === "project" && project && !mixerReady && <Waveform assetId={asset.id} time={time} onSeek={seekTo} />}
        <Stack direction="row" spacing={1.5} sx={{ alignItems: "center" }}>
          <Typography className="time-label">{formatTime(time)}</Typography>
          <Slider
            size="small"
            min={0}
            max={duration || 1}
            step={0.05}
            value={Math.min(time, duration || 1)}
            aria-label="播放进度"
            onChange={(_, value) => {
              seekTo(Number(value));
            }}
          />
          <Typography className="time-label">{formatTime(duration)}</Typography>
        </Stack>
        <Stack
          direction="row"
          sx={{
            alignItems: "center",
            justifyContent: "space-between",
            flexWrap: "wrap",
            gap: 1,
          }}
        >
          <Stack direction="row" className="playback-buttons" sx={{ alignItems: "center", gap: 0.5, minWidth: 0 }}>
            <Tooltip title="从头重唱">
              <IconButton
                data-playback-passthrough=""
                aria-label="从头播放"
                onClick={() => {
                  seekTo(0);
                }}
              >
                <ReplayRounded />
              </IconButton>
            </Tooltip>
            <Tooltip title="后退 5 秒 (←)">
              <IconButton
                data-playback-passthrough=""
                aria-label="后退 5 秒"
                onClick={() => {
                  seekTo(Math.max(0, time - 5));
                }}
              >
                <Replay5Rounded />
              </IconButton>
            </Tooltip>
            <IconButton
              data-playback-passthrough=""
              className="play-control"
              aria-label={playing ? "暂停" : "播放"}
              onClick={toggle}
            >
              {playing ? <PauseRounded /> : <PlayArrowRounded />}
            </IconButton>
            <Tooltip title="前进 5 秒 (→)">
              <IconButton
                data-playback-passthrough=""
                aria-label="前进 5 秒"
                onClick={() => {
                  seekTo(Math.min(duration || time + 5, time + 5));
                }}
              >
                <Forward5Rounded />
              </IconButton>
            </Tooltip>
            <VolumeUpRounded
              sx={{ fontSize: 18, ml: 1, color: "text.secondary" }}
            />
            <Slider
              size="small"
              aria-label="音量"
              min={0}
              max={1}
              step={0.01}
              value={volume}
              onChange={(_, value) => setVolume(Number(value))}
              sx={{ width: 64, minWidth: 36, mr: 1 }}
            />
          </Stack>
          <Stack direction="row" sx={{ alignItems: "center", gap: 1, flexWrap: "wrap" }}>
            {canSwitchTrack && !mixerReady && (
              <ToggleButtonGroup size="small" exclusive value={original ? "original" : "instrumental"}
                aria-label="播放音轨" onChange={(_, value) => { if (value) setOriginal(value === "original"); }}>
                <ToggleButton value="original">原声</ToggleButton>
                <ToggleButton value="instrumental">伴奏</ToggleButton>
              </ToggleButtonGroup>
            )}
            <Select
              size="small"
              value={rate}
              onChange={(event) => {
                const nextRate = Number(event.target.value);
                stopPractice();
                setRate(nextRate);
                onRateChange?.(nextRate);
                rememberSong(asset.id, { rate: nextRate }, true);
              }}
              inputProps={{ "aria-label": "播放速度" }}
              sx={{ fontSize: 12 }}
            >
              {[...new Set([0.5, 0.75, 0.9, 1, 1.1, 1.25, 1.5, rate])].sort((a, b) => a - b).map((value) => (
                <MenuItem key={value} value={value}>
                  {value}×
                </MenuItem>
              ))}
            </Select>
          </Stack>
        </Stack>
        {!splitMixer && extraControls}
      </div>
    </div>
    {splitMixer && <div className="player-extension panel">{extraControls}</div>}
    </>
  );
}

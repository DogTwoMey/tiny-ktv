import { useEffect, useMemo, useRef, useState } from "react";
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
  FullscreenRounded,
  PauseRounded,
  PlayArrowRounded,
  ReplayRounded,
  VolumeUpRounded,
} from "@mui/icons-material";
import { api, mediaUrl, trackAudioUrl } from "./api";
import { formatTime, singerTimelineColor } from "./lyrics";
import LyricOverlay from "./LyricOverlay";
import OutputControls from "./OutputControls";
import TrackMixer, { type TrackRow } from "./TrackMixer";
import Waveform from "./Waveform";
import type { PlaybackClock } from "./output";
import type { Asset, PracticeBookmark, Project, Settings } from "./types";
import { applyTrackPreset, effectiveTrackVolumes, exportSingerMix, exportTrackGains, singerTracksForProject, syncTrackAudio, type TrackMixState } from "./trackAudio";

import { rememberSong, songContext } from "./workspace";
import { practiceDelay } from "./practiceTiming";

interface Stem { id: string; label: string; available: boolean }
interface TrackCatalog { key: string; stems: Stem[]; peaks: Record<string, number[]> }
const trackOrder = ["source", "instrumental", "male", "female", "vocals", "processed", "harmony", "drums", "bass", "guitar", "keys", "other"];
const trackColors: Record<string, string> = { source: "#607d8b", instrumental: "#4e9c83", male: "#78c8ff", female: "#ff91c3", vocals: "#c9a1ff", processed: "#d8a25e" };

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
  autoPlay?: boolean;
  suspended?: boolean;
  keyboardEnabled?: boolean;
  mixResetKey?: number;
  initialTime?: number;
  initialRate?: number;
  mixRecipe?: { gains: Record<string, number>; singer_gains?: Record<string, number>; singer_solo?: string[] };
  onTrackMixChange?: (gains: Record<string, number>, singerGains: Record<string, number>, singerSolo: string[]) => void;
  onSavePractice?: (bookmarks: PracticeBookmark[]) => void;
  practiceSaving?: boolean;
  onApplyTrackMix?: (gains: Record<string, number>, singerGains: Record<string, number>, singerSolo: string[]) => void;
}

// Resolve the familiar playback keys while leaving focused controls to the browser.
export function playbackShortcut(event: KeyboardEvent): -5 | 5 | "toggle" | null {
  if (event.defaultPrevented || event.altKey || event.ctrlKey || event.metaKey || event.shiftKey || event.isComposing)
    return null;
  const target = event.target as Element | null;
  if (target?.closest?.('input, textarea, select, button, a, summary, [contenteditable], [role="slider"], [role="dialog"], [role="listbox"], [role="menu"]'))
    return null;
  if (event.key === "ArrowLeft") return -5;
  if (event.key === "ArrowRight") return 5;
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
  autoPlay,
  suspended,
  keyboardEnabled = true,
  mixResetKey = 0,
  onApplyTrackMix,
  initialTime, initialRate, mixRecipe, onTrackMixChange, onSavePractice, practiceSaving,
}: Props) {
  const video = useRef<HTMLVideoElement>(null);
  const restoreTime = useRef(initialTime ?? songContext(asset.id).time);
  const mixAudio = useRef<AudioContext | null>(null);
  const gainNodes = useRef(new Map<HTMLAudioElement, GainNode>());
  const prepareMixAudio = () => {
    if (!mixRecipe) return;
    const context = mixAudio.current ?? new AudioContext(); mixAudio.current = context;
    for (const audio of Object.values(trackElements.current)) {
      if (!audio || gainNodes.current.has(audio)) continue;
      const source = context.createMediaElementSource(audio), gain = context.createGain();
      source.connect(gain).connect(context.destination); gainNodes.current.set(audio, gain);
    }
    void context.resume().catch(() => setError("请再次点击播放，允许混音试听。"));
  };
  const gainWriter = (audio: HTMLAudioElement, gain: number) => {
    const node = gainNodes.current.get(audio);
    if (node) { audio.volume = 1; node.gain.value = gain; }
    else audio.volume = Math.min(1, gain);
  };
  const stage = useRef<HTMLDivElement>(null);
  const [playing, setPlaying] = useState(false);
  const [time, setTime] = useState(restoreTime.current);
  const [duration, setDuration] = useState(project?.duration || 0);
  const [volume, setVolume] = useState(0.8);
  const [rate, setRate] = useState(initialRate ?? songContext(asset.id).rate ?? 1);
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
  const singerTracks = useMemo(() => singerTracksForProject(project), [project?.cues]);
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
  const trackRef = (id: string) => trackRefs.current[id] ?? (trackRefs.current[id] = node => { trackElements.current[id] = node; });
  const audition = useRef<HTMLAudioElement>(null);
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
    if (mixerReady) syncTrackAudio(media, trackElements.current, tracks, volume, { forceSeek: true, ...(mixRecipe ? { setVolume: gainWriter } : {}) });
    setTime(next);
    onTime?.(next);
  };
  useEffect(() => { if (suspended) { stopPractice(); video.current?.pause(); } }, [suspended, mediaKey]);
  useEffect(() => () => { practiceToken.current++; clearTimeout(practiceTimer.current); void practiceAudio.current?.close(); void mixAudio.current?.close(); rememberSong(asset.id, clock.current, true); }, [asset.id]);

  useEffect(() => {
    if (!project || asset.kind !== "project") return;
    let active = true;
    void api<{ stems: Stem[] }>(`/assets/${asset.id}/production`).then(result => {
      if (!active) return;
      const sorted = [...result.stems].sort((a, b) => trackOrder.indexOf(a.id) - trackOrder.indexOf(b.id));
      const available = sorted.filter(stem => stem.available);
      const selected = available.find(stem => stem.id === "instrumental") || available.find(stem => stem.id === "source") || available.find(stem => stem.id === "processed") || available[0];
      setOriginal(false);
      setCatalog({ key: trackKey, stems: sorted, peaks: {} });
      const recipe = project.mix_settings as { gains?: Record<string, number>; singer_gains?: Record<string, number>; singer_solo?: string[] } | undefined;
      setTrackSelection({ key: trackKey, tracks: [
        ...sorted.map(stem => ({ id: stem.id, gain: recipe?.gains?.[stem.id] !== undefined ? Math.min(1, 10 ** (recipe.gains[stem.id] / 20)) : 1,
          muted: !stem.available || (recipe?.gains ? recipe.gains[stem.id] === undefined : stem.id !== selected?.id), solo: false })),
        ...singerTracksForProject(project).map(singer => ({ ...singer, gain: recipe?.singer_gains?.[singer.singerId!] ?? 1,
          solo: !!recipe?.singer_solo?.includes(singer.singerId!) })),
      ] });
      for (const stem of available) {
        void api<{ peaks: number[] }>(`/assets/${asset.id}/tracks/${stem.id}/waveform?bins=800`).then(wave => {
          if (active) setCatalog(previous => previous?.key === trackKey ? { ...previous, peaks: { ...previous.peaks, [stem.id]: wave.peaks } } : previous);
        }).catch(() => {});
      }
    }).catch(() => { if (active) setCatalog({ key: trackKey, stems: [], peaks: {} }); });
    return () => { active = false; };
  }, [trackKey, !!project, mixResetKey]);

  useEffect(() => {
    setTime(restoreTime.current);
    setPlaying(false);
    setError("");
    setOriginal(false);
    const context = songContext(asset.id);
    restoreTime.current = context.time;
    setLoopA(context.practice?.a ?? null);
    setLoopB(context.practice?.b ?? null);
    setDuration(project?.duration || 0);
  }, [mediaKey]);

  useEffect(() => {
    if (seek) seekTo(seek.time);
  }, [seek]);

  useEffect(() => {
    const media = video.current;
    const audio = audition.current;
    if (!media) return;
    media.volume = volume;
    media.playbackRate = rate;
    media.muted = original || mixerReady;
    if (audio) {
      audio.volume = volume;
      audio.playbackRate = rate;
    }
  }, [volume, rate, original, mixerReady, mediaKey]);

  useEffect(() => {
    const media = video.current;
    if (!media) return;
    let frame = 0;
    const tick = () => {
      if (loopA !== null && loopB !== null && media.currentTime >= loopB) {
        if (practiceRun.current) { finishPracticeRound(); return; }
        seekTo(loopA);
      }
      setTime(media.currentTime);
      onTime?.(media.currentTime);
      if (mixerReady) syncTrackAudio(media, trackElements.current, tracks, volume,
        { ...(mixRecipe ? { setVolume: gainWriter } : {}), onError: id => setError(`${stems.find(stem => stem.id === id)?.label || id}音轨未能开始播放；请暂停后重播或重新启用该轨。`) });
      const audio = audition.current;
      if (
        original &&
        audio &&
        Math.abs(audio.currentTime - media.currentTime) > 0.15
      )
        audio.currentTime = media.currentTime;
      frame = requestAnimationFrame(tick);
    };
    if (playing) frame = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(frame);
  }, [playing, original, onTime, loopA, loopB, mediaKey, mixerReady, tracks, volume]);

  useEffect(() => {
    if (mixerReady && video.current) syncTrackAudio(video.current, trackElements.current, tracks, volume,
      { ...(mixRecipe ? { setVolume: gainWriter } : {}), onError: id => setError(`${stems.find(stem => stem.id === id)?.label || id}音轨未能开始播放；请暂停后重播或重新启用该轨。`) });
  }, [mixerReady, tracks, volume, rate, playing]);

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
    : audibleIds.length === 1 && audibleIds[0] === "instrumental" ? "伴奏" : "分轨混音";
  const trackRows: TrackRow[] = stems.filter(stem => stem.available || ["source", "instrumental", "male", "female"].includes(stem.id)).map(stem => {
    const state = tracks.find(track => track.id === stem.id);
    const segments = (stem.id === "male" || stem.id === "female") && project?.singer_mode === "voices"
      ? project.cues.filter(cue => cue.role === stem.id && !!cue.singer_id || cue.role === "duet").map(cue => ({ start: cue.start, end: cue.end,
          label: cue.singer_id ? project.singers?.[cue.singer_id]?.display_name || cue.singer_id : "合唱", color: singerTimelineColor(cue, project) })) : undefined;
    return { id: stem.id, label: stem.label, color: trackColors[stem.id] || "#9aadc1", available: stem.available,
      unavailableReason: failedIds.has(stem.id) ? "读取失败" : undefined,
      peaks: catalog?.key === trackKey ? catalog.peaks[stem.id] : undefined, segments,
      muted: state?.muted ?? true, solo: state?.solo ?? false, gain: state?.gain ?? 1,
      children: tracks.filter(track => track.parentId === stem.id).map(singer => {
        const label = project?.singers?.[singer.singerId!]?.display_name || singer.singerId!;
        const cue = project?.cues.find(item => item.singer_id === singer.singerId);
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
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [mediaKey, suspended, keyboardEnabled, onTime, mixerReady, tracks, volume]);

  const extraControls = <>
    {mixerReady && <>
      <Stack direction="row" sx={{ gap: 1, flexWrap: "wrap", my: 1 }}>
        <Button size="small" variant={mixLabel === "原声" ? "contained" : "outlined"} disabled={!stems.some(stem => stem.id === "source" && stem.available)} onClick={() => usePreset(["source"])}>原声</Button>
        <Button size="small" variant={mixLabel === "伴奏" ? "contained" : "outlined"} disabled={!stems.some(stem => stem.id === "instrumental" && stem.available)} onClick={() => usePreset(["instrumental"])}>纯伴奏</Button>
        <Button size="small" disabled={!stems.some(stem => stem.id === "instrumental" && stem.available) || !stems.some(stem => stem.id === "female" && stem.available)} onClick={() => usePreset(["instrumental", "female"])}>我唱男声</Button>
        <Button size="small" disabled={!stems.some(stem => stem.id === "instrumental" && stem.available) || !stems.some(stem => stem.id === "male" && stem.available)} onClick={() => usePreset(["instrumental", "male"])}>我唱女声</Button>
      </Stack>
      <TrackMixer key={trackKey} maxGain={mixRecipe ? 10 ** (12 / 20) : 1} tracks={trackRows} time={time} duration={duration} onSeek={seekTo}
        onToggleMute={id => setTrack(id, track => ({ ...track, muted: !track.muted, solo: track.muted ? track.solo : false }))}
        onToggleSolo={id => setTrack(id, track => ({ ...track, solo: !track.solo, muted: false }))}
        onGainChange={(id, gain) => setTrack(id, track => ({ ...track, gain }))} />
      {onApplyTrackMix && <Button size="small" variant="outlined" disabled={!audibleIds.length}
        onClick={() => {
          const { singerGains, singerSolo } = exportSingerMix(tracks);
          onApplyTrackMix(exportTrackGains(tracks, audibleIds), singerGains, singerSolo);
        }}>应用到混音配方</Button>}
      {audibleIds.length > 1 && audibleIds.some(id => ["source", "processed", "vocals"].includes(id)) &&
        <Typography variant="caption" color="warning.main">原声、当前混音或完整人声与其他轨道可能重复叠加，请试听检查音量。</Typography>}
      {singerTracks.length > 0 && <Typography variant="caption" color="text.secondary">展开男声或女声可调整角色片段。控制按歌词时间作用于性别声轨；同时演唱的同声部共享音频，重叠时采用较高音量。</Typography>}
    </>}
    <Stack direction="row" sx={{ gap: 1, mt: 1, flexWrap: "wrap", alignItems: "center" }}>
      <Button size="small" onClick={() => { setLoopA(time); setLoopB(null); }}>设置 A · {loopA === null ? "起点" : formatTime(loopA)}</Button>
      <Button size="small" disabled={loopA === null || time <= loopA + .15} onClick={() => setLoopB(time)}>设置 B · {loopB === null ? "终点" : formatTime(loopB)}</Button>
      <Button size="small" disabled={loopA === null && !practiceStatus} onClick={() => { stopPractice(); video.current?.pause(); setLoopA(null); setLoopB(null); }}>停止练习 / 清除循环</Button>
      {loopA !== null && loopB !== null && <Chip size="small" label="A–B 循环练唱" color="secondary" />}
    </Stack>
    {project && onSavePractice && <div className="practice-controls">
      <Stack direction="row" sx={{ gap: 1, flexWrap: "wrap", my: 1 }}>
        <TextField size="small" type="number" label="重复次数" value={repeats} onChange={event => setRepeats(Number(event.target.value))} sx={{ width: 110 }} />
        <TextField size="small" type="number" label="预备拍数" value={countIn} onChange={event => setCountIn(Number(event.target.value))} sx={{ width: 110 }} />
        <TextField size="small" type="number" label="预备拍 BPM" value={bpm} onChange={event => setBpm(Number(event.target.value))} sx={{ width: 130 }} />
        <TextField size="small" type="number" label="间隔休息（秒）" value={rest} onChange={event => setRest(Number(event.target.value))} sx={{ width: 150 }} />
      </Stack>
      <Typography variant="body2">点击一句歌词，从该句开始练习。练习速度属于当前歌曲；音高处理可在混音页制作试听。</Typography>
      <div className="practice-cues">{project.cues.map((cue, index) => <Button key={index} onClick={() => startPractice({ id: "current", name: cue.tokens.map(token => token.text).join(""), start: cue.start, end: cue.end, rate, repeats, count_in: countIn, bpm, rest })}>{formatTime(cue.start)} · {cue.tokens.map(token => token.text).join("")}</Button>)}</div>
      <Stack direction="row" sx={{ gap: 1, flexWrap: "wrap", mt: 2 }}><TextField size="small" label="书签名称" value={practiceName} onChange={event => setPracticeName(event.target.value)} /><Button disabled={practiceSaving || loopA === null || loopB === null || !practiceName.trim()} onClick={() => { const bookmark = { id: crypto.randomUUID(), name: practiceName.trim(), start: loopA! - settings.lyric_offset, end: loopB! - settings.lyric_offset, rate, repeats, count_in: countIn, bpm, rest }; try { practiceDelay(bookmark, true); onSavePractice([...(project.practice_bookmarks || []), bookmark]); } catch (cause) { setError((cause as Error).message); } }}>保存练习书签</Button></Stack>
      {(project.practice_bookmarks || []).map(bookmark => <Stack key={bookmark.id} direction="row" spacing={1}><Button onClick={() => { setPracticeName(bookmark.name); setRepeats(bookmark.repeats); setCountIn(bookmark.count_in); setBpm(bookmark.bpm); setRest(bookmark.rest); startPractice(bookmark); }}>{bookmark.name} · {bookmark.rate}× · {bookmark.repeats} 次</Button><Button disabled={practiceSaving} onClick={() => onSavePractice(project.practice_bookmarks!.filter(item => item.id !== bookmark.id))}>删除书签</Button></Stack>)}
      {practiceStatus && <Typography role="status">{practiceStatus}</Typography>}
    </div>}
    {error && <Alert severity="warning" sx={{ mt: 1 }} onClose={() => setError("")}>{error}</Alert>}
  </>;

  return (
    <>
    <div className={`player ${compact ? "player-compact" : ""}`}>
      <div className="video-stage" ref={stage}>
        <video
          key={mediaKey}
          ref={video}
          src={mediaUrl(asset.id, false, project?.preview)}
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
            event.currentTarget.volume = volume;
            event.currentTarget.playbackRate = rate;
            event.currentTarget.muted = original || mixerReady;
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
          onError={() =>
            setError(
              "媒体暂时无法播放。生成预览可能需要一点时间；也请检查浏览器是否支持该视频。",
            )
          }
          onClick={toggle}
        />
        {asset.kind === "project" && project && !mixerReady && (
          <audio
            ref={audition}
            src={mediaUrl(asset.id, true)}
            preload="none"
            onError={() => {
              setOriginal(false);
              setError("原声试听不可用。");
            }}
          />
        )}
        {mixerReady && stems.filter(stem => stem.available).map(stem => <audio key={stem.id}
          ref={trackRef(stem.id)}
          src={trackAudioUrl(asset.id, stem.id)} preload="metadata"
          onLoadedMetadata={() => { if (video.current) syncTrackAudio(video.current, trackElements.current, tracks, volume, { forceSeek: true, ...(mixRecipe ? { setVolume: gainWriter } : {}) }); }}
          onError={() => disableFailedTrack(stem.id, stem.label)} />)}
        <div className="stage-top">
          <Chip size="small" label={project ? mixerReady ? mixLabel : original || !canSwitchTrack ? "原声" : "伴奏" : "播放中"} />
          <span className="stage-title">{asset.title}</span>
        </div>
        {!playing && time === 0 && (
          <button className="stage-play" onClick={toggle} aria-label="播放歌曲">
            <PlayArrowRounded sx={{ fontSize: 46 }} />
          </button>
        )}
        {project && <LyricOverlay project={project} settings={settings} time={time} />}
        <Tooltip title="全屏欢唱">
          <IconButton
            className="fullscreen"
            aria-label="全屏欢唱"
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
            <FullscreenRounded />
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
          <Stack direction="row" spacing={0.5} sx={{ alignItems: "center" }}>
            <IconButton
              aria-label="从头播放"
              onClick={() => {
                seekTo(0);
              }}
            >
              <ReplayRounded />
            </IconButton>
            <IconButton
              className="play-control"
              aria-label={playing ? "暂停" : "播放"}
              onClick={toggle}
            >
              {playing ? <PauseRounded /> : <PlayArrowRounded />}
            </IconButton>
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
              sx={{ width: 64, mx: 1 }}
            />
          </Stack>
          <Stack direction="row" spacing={1} sx={{ alignItems: "center" }}>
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
              onChange={(event) => { stopPractice(); setRate(Number(event.target.value)); rememberSong(asset.id, { rate: Number(event.target.value) }, true); }}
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
      {!compact && <OutputControls asset={asset} clock={clock} />}
    </div>
    {splitMixer && <div className="player-extension panel">{extraControls}</div>}
    </>
  );
}

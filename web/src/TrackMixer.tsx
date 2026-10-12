import { useId, useState } from "react";
import "./TrackMixer.css";

export interface TrackRow {
  id: string;
  label: string;
  color: string;
  available: boolean;
  unavailableReason?: string;
  peaks?: number[];
  segments?: { start: number; end: number; label: string; color: string }[];
  muted: boolean;
  solo: boolean;
  gain: number;
  children?: TrackRow[];
}

interface Props {
  tracks: TrackRow[];
  maxGain?: number;
  time: number;
  duration: number;
  onSeek: (time: number) => void;
  onToggleMute: (id: string) => void;
  onToggleSolo: (id: string) => void;
  onGainChange: (id: string, gain: number) => void;
}

const waveformPaths = new WeakMap<number[], string>();

// Draw one centered waveform bar per sample returned by the server.
export function waveformPath(peaks: number[]): string {
  const cached = waveformPaths.get(peaks);
  if (cached) return cached;
  const path = peaks.map((peak, index) => {
    const height = Number.isFinite(peak) ? Math.max(1, Math.min(18, Math.abs(peak) * 18)) : 1;
    return `M${index + 0.5} ${20 - height}v${height * 2}`;
  }).join(" ");
  waveformPaths.set(peaks, path);
  return path;
}

// Render the project's playable stems against one shared playback clock.
export default function TrackMixer({ tracks, time, duration, onSeek, onToggleMute, onToggleSolo, onGainChange, maxGain = 1 }: Props) {
  const [expanded, setExpanded] = useState<string[]>([]);
  const groupId = useId();
  const position = duration > 0 ? Math.max(0, Math.min(1, time / duration)) : 0;
  const row = (track: TrackRow, child = false) => {
    const hasChildren = !!track.children?.length;
    const isExpanded = expanded.includes(track.id);
    const clipId = `${groupId}-${track.id}-clip`;
    return <div className={`track-mixer-row${child ? " track-mixer-child" : ""}${track.available ? "" : " unavailable"}`} key={track.id} style={{ "--track-color": track.color } as React.CSSProperties}>
        <div className="track-mixer-identity">
          {hasChildren ? <button type="button" className="track-mixer-expand" aria-label={`${track.label}角色片段`} aria-expanded={isExpanded} aria-controls={`${groupId}-${track.id}`}
            onClick={() => setExpanded(previous => previous.includes(track.id) ? previous.filter(id => id !== track.id) : [...previous, track.id])}>
            <span className="track-mixer-swatch" aria-hidden="true" /><span className="track-mixer-name">{track.label}</span><span className="track-mixer-count">{track.children!.length}</span><span className="track-mixer-chevron" aria-hidden="true">{isExpanded ? "▾" : "▸"}</span>
          </button> : <><span className="track-mixer-swatch" aria-hidden="true" /><span className="track-mixer-name" title={track.label}>{track.label}</span></>}
          {!track.available && <span className="track-mixer-unavailable">{track.unavailableReason || "未生成"}</span>}
        </div>
        <div className="track-mixer-actions">
          <button type="button" title={`${track.label}静音`} aria-label={`${track.label}静音`} aria-pressed={track.muted} disabled={!track.available} className={track.muted ? "active mute" : ""} onClick={() => onToggleMute(track.id)}>M</button>
          <button type="button" title={`${track.label}独奏`} aria-label={`${track.label}独奏`} aria-pressed={track.solo} disabled={!track.available} className={track.solo ? "active solo" : ""} onClick={() => onToggleSolo(track.id)}>S</button>
        </div>
        <div className="track-mixer-wave" role="slider" tabIndex={track.available ? 0 : -1} aria-disabled={!track.available} aria-label={`${track.label}波形定位`} aria-valuemin={0} aria-valuemax={duration} aria-valuenow={Math.min(time, duration)} onPointerDown={event => {
          if (!track.available || duration <= 0) return;
          const bounds = event.currentTarget.getBoundingClientRect();
          if (bounds.width > 0) onSeek(Math.max(0, Math.min(duration, (event.clientX - bounds.left) / bounds.width * duration)));
        }} onKeyDown={event => {
          if (!track.available || duration <= 0) return;
          const target = event.key === "ArrowRight" ? time + .1 : event.key === "ArrowLeft" ? time - .1 : event.key === "Home" ? 0 : event.key === "End" ? duration : null;
          if (target !== null) { event.preventDefault(); onSeek(Math.max(0, Math.min(duration, target))); }
        }}>
          {track.peaks?.length ? <svg viewBox={`0 0 ${track.peaks.length} 40`} preserveAspectRatio="none" aria-hidden="true">
            {child && duration > 0 && <defs><clipPath id={clipId} clipPathUnits="objectBoundingBox">{track.segments?.map((segment, index) => {
              const start = Math.max(0, Math.min(1, segment.start / duration));
              const end = Math.max(start, Math.min(1, segment.end / duration));
              return <rect key={index} x={start} y="0" width={end - start} height="1" />;
            })}</clipPath></defs>}
            <path d={waveformPath(track.peaks)} clipPath={child && duration > 0 ? `url(#${clipId})` : undefined} />
          </svg> : <span className="track-mixer-wave-empty">{track.available ? "波形载入中" : "无音轨"}</span>}
          {track.available && duration > 0 && track.segments?.map((segment, index) => {
            const start = Math.max(0, Math.min(duration, segment.start));
            const end = Math.max(0, Math.min(duration, segment.end));
            return end > start && <span key={`${index}-${segment.start}`} className="track-mixer-segment" title={segment.label} aria-label={segment.label} style={{ left: `${start / duration * 100}%`, width: `${(end - start) / duration * 100}%`, backgroundColor: segment.color }} />;
          })}
          <span className="track-mixer-playhead" style={{ left: `${position * 100}%` }} aria-hidden="true" />
        </div>
        <div className="track-mixer-gain"><input type="range" min="0" max={child ? 1 : maxGain} step="0.01" value={track.gain} aria-label={`${track.label}音量`} disabled={!track.available} onChange={event => onGainChange(track.id, Number(event.target.value))} /><span>{Math.round(track.gain * 100)}%</span></div>
      </div>;
  };
  return <section className="track-mixer" aria-label="音轨混音台">
    <div className="track-mixer-heading"><strong>音轨</strong><span>点击波形定位 · M 静音 · S 独奏</span></div>
    <div className="track-mixer-list">
      {tracks.map(track => <div key={track.id} className="track-mixer-group">
        {row(track)}
        {!!track.children?.length && <div className="track-mixer-children" id={`${groupId}-${track.id}`} hidden={!expanded.includes(track.id)}>
          <div className="track-mixer-child-heading">角色片段 <span>音量随性别总轨调整</span></div>
          {track.children.map(child => row(child, true))}
        </div>}
      </div>)}
    </div>
  </section>;
}

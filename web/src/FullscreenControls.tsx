import { useMemo, useState, type PointerEvent } from "react";
import { IconButton, Slider } from "@mui/material";
import { PauseRounded, PlayArrowRounded, VolumeOffRounded, VolumeUpRounded } from "@mui/icons-material";
import { lyricTimelineRows } from "./features/studio/timelineView";
import { activeCues, cueText, formatTime, singerTimelineColor } from "./lyrics";
import type { Project } from "./types";

interface Props {
  project?: Project | null;
  offset: number;
  time: number;
  duration: number;
  playing: boolean;
  volume: number;
  onToggle: () => void;
  onSeek: (time: number) => void;
  onVolume: (volume: number) => void;
}

export default function FullscreenControls({
  project, offset, time, duration, playing, volume, onToggle, onSeek, onVolume,
}: Props) {
  const [hover, setHover] = useState<number>();
  const length = Number.isFinite(duration) && duration > 0 ? duration : 0;
  const blocks = useMemo(() => {
    if (!length || !project?.cues.length) return null;
    return lyricTimelineRows(project, []).map(row => (
      <div key={row.id}>
        {row.cueIndices.map(index => {
          const cue = project.cues[index];
          const start = Math.max(0, cue.start + offset);
          const end = Math.min(length, cue.end + offset);
          return end > start && <span key={index} style={{
            left: `${start / length * 100}%`,
            width: `${(end - start) / length * 100}%`,
            backgroundColor: singerTimelineColor(cue, project),
          }} />;
        })}
      </div>
    ));
  }, [project, length, offset]);

  const preview = (event: PointerEvent<HTMLDivElement>) => {
    const { left, width } = event.currentTarget.getBoundingClientRect();
    if (width && length) setHover(Math.max(0, Math.min(1, (event.clientX - left) / width)));
  };
  const previewTime = (hover ?? 0) * length;
  const lines = hover !== undefined && project ? activeCues(project.cues, previewTime - offset) : [];
  const percent = Math.round(volume * 100);

  return (
    <div className="fullscreen-controls" onPointerUpCapture={event => {
      const controls = event.currentTarget;
      // NOTE: MUI focuses the thumb on the next frame, even after a quick click.
      requestAnimationFrame(() => controls.querySelector<HTMLInputElement>("input:focus")?.blur());
    }}>
      <IconButton data-playback-passthrough="" color="inherit" aria-label={playing ? "暂停" : "播放"} onClick={onToggle}>
        {playing ? <PauseRounded /> : <PlayArrowRounded />}
      </IconButton>
      <span>{formatTime(time)}</span>
      <div className="fullscreen-seek" onPointerMove={preview} onPointerDown={preview}
        onPointerLeave={() => setHover(undefined)} onPointerCancel={() => setHover(undefined)}>
        {blocks && <div className="fullscreen-cues" aria-hidden="true">{blocks}</div>}
        <Slider aria-label="全屏播放进度" aria-valuetext={formatTime(time)} disabled={!length}
          min={0} max={length || 1} step={0.05} value={Math.min(time, length)}
          onChange={(_, value) => onSeek(Number(value))} />
        {hover !== undefined && <div className="fullscreen-preview" role="tooltip"
          style={{ left: `${hover * 100}%`, transform: `translateX(-${hover * 100}%)` }}>
          <time>{formatTime(previewTime)}</time>
          {lines.map((cue, index) => <div key={index} style={{ borderColor: singerTimelineColor(cue, project ?? undefined) }}>
            {cueText(cue)}
          </div>)}
        </div>}
      </div>
      <span>{formatTime(length)}</span>
      <div className="fullscreen-volume">
        {volume ? <VolumeUpRounded fontSize="small" /> : <VolumeOffRounded fontSize="small" />}
        <Slider aria-label="全屏音量" aria-valuetext={`${percent}%`} min={0} max={1} step={0.01}
          value={volume} onChange={(_, value) => onVolume(Number(value))} />
        <span>{percent}%</span>
      </div>
    </div>
  );
}

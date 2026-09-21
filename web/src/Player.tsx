import { useEffect, useRef, useState } from "react";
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
  Typography,
} from "@mui/material";
import {
  FullscreenRounded,
  PauseRounded,
  PlayArrowRounded,
  ReplayRounded,
  VolumeUpRounded,
} from "@mui/icons-material";
import { mediaUrl } from "./api";
import { formatTime } from "./lyrics";
import LyricOverlay from "./LyricOverlay";
import OutputControls from "./OutputControls";
import Waveform from "./Waveform";
import type { PlaybackClock } from "./output";
import type { Asset, Project, Settings } from "./types";

interface Props {
  asset: Asset;
  project?: Project | null;
  settings: Settings;
  seek?: { time: number; key: number };
  onTime?: (time: number) => void;
  onEnded?: () => void;
  compact?: boolean;
  autoPlay?: boolean;
  suspended?: boolean;
}

// A single media clock drives video and lyrics; the host muxes the backing track.
export default function Player({
  asset,
  project,
  settings,
  seek,
  onTime,
  onEnded,
  compact,
  autoPlay,
  suspended,
}: Props) {
  const video = useRef<HTMLVideoElement>(null);
  const stage = useRef<HTMLDivElement>(null);
  const [playing, setPlaying] = useState(false);
  const [time, setTime] = useState(0);
  const [duration, setDuration] = useState(project?.duration || 0);
  const [volume, setVolume] = useState(0.8);
  const [rate, setRate] = useState(1);
  const [error, setError] = useState("");
  const [original, setOriginal] = useState(false);
  const mediaKey = `${asset.id}-${project?.preview || ""}`;
  const audition = useRef<HTMLAudioElement>(null);
  const [loopA, setLoopA] = useState<number | null>(null);
  const [loopB, setLoopB] = useState<number | null>(null);
  const clock = useRef<PlaybackClock>({ time: 0, playing: false, rate: 1 });
  clock.current = { time, playing, rate };
  useEffect(() => { if (suspended) video.current?.pause(); }, [suspended, mediaKey]);

  useEffect(() => {
    setTime(0);
    setPlaying(false);
    setError("");
    setOriginal(false);
    setLoopA(null);
    setLoopB(null);
    setDuration(project?.duration || 0);
  }, [mediaKey]);

  useEffect(() => {
    const media = video.current;
    if (media && seek) {
      media.currentTime = seek.time;
      if (audition.current) audition.current.currentTime = seek.time;
      setTime(seek.time);
    }
  }, [seek]);

  useEffect(() => {
    const media = video.current;
    const audio = audition.current;
    if (!media) return;
    media.volume = volume;
    media.playbackRate = rate;
    media.muted = original;
    if (audio) {
      audio.volume = volume;
      audio.playbackRate = rate;
    }
  }, [volume, rate, original, mediaKey]);

  useEffect(() => {
    const media = video.current;
    if (!media) return;
    let frame = 0;
    const tick = () => {
      if (loopA !== null && loopB !== null && media.currentTime >= loopB) {
        media.currentTime = loopA;
        if (audition.current) audition.current.currentTime = loopA;
      }
      setTime(media.currentTime);
      onTime?.(media.currentTime);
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
  }, [playing, original, onTime, loopA, loopB, mediaKey]);

  useEffect(() => {
    const media = video.current;
    const audio = audition.current;
    if (!media || !audio) return;
    audio.currentTime = media.currentTime;
    if (playing && original)
      audio.play().catch(() => {
        setOriginal(false);
        setError("原声试听无法播放，请重新点击播放。");
      });
    else audio.pause();
  }, [playing, original, mediaKey]);

  const toggle = () => {
    if (!video.current) return;
    if (video.current.paused)
      video.current
        .play()
        .catch(() => setError("浏览器尚未允许播放，请再次点击播放按钮。"));
    else video.current.pause();
  };

  return (
    <div className={`player ${compact ? "player-compact" : ""}`}>
      <div className="video-stage" ref={stage}>
        <video
          key={mediaKey}
          ref={video}
          src={mediaUrl(asset.id, false, project?.preview)}
          playsInline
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
            event.currentTarget.muted = original;
          }}
          onTimeUpdate={(event) => {
            setTime(event.currentTarget.currentTime);
            onTime?.(event.currentTarget.currentTime);
          }}
          onEnded={() => {
            if (loopA !== null && loopB !== null && video.current) {
              video.current.currentTime = loopA;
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
        {project && (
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
        <div className="stage-top">
          <Chip size="small" label={original ? "原声试听" : "练唱播放"} />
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
        {compact && project && <Waveform assetId={asset.id} time={time} onSeek={(position) => {
          if (video.current) video.current.currentTime = position;
          if (audition.current) audition.current.currentTime = position;
          setTime(position); onTime?.(position);
        }} />}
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
              if (video.current) video.current.currentTime = Number(value);
              if (audition.current)
                audition.current.currentTime = Number(value);
              setTime(Number(value));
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
                if (video.current) video.current.currentTime = 0;
                if (audition.current) audition.current.currentTime = 0;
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
            {project && (
              <Button
                size="small"
                color={original ? "secondary" : "inherit"}
                onClick={() => setOriginal(!original)}
              >
                {original ? "切回伴奏" : "原声试听"}
              </Button>
            )}
            <Select
              size="small"
              value={rate}
              onChange={(event) => setRate(Number(event.target.value))}
              inputProps={{ "aria-label": "播放速度" }}
              sx={{ fontSize: 12 }}
            >
              {[0.5, 0.75, 0.9, 1, 1.1, 1.25, 1.5].map((value) => (
                <MenuItem key={value} value={value}>
                  {value}×
                </MenuItem>
              ))}
            </Select>
          </Stack>
        </Stack>
        <Stack direction="row" sx={{ gap: 1, mt: 1, flexWrap: "wrap", alignItems: "center" }}>
          <Button size="small" onClick={() => { setLoopA(time); setLoopB(null); }}>设置 A · {loopA === null ? "起点" : formatTime(loopA)}</Button>
          <Button size="small" disabled={loopA === null || time <= loopA + .15} onClick={() => setLoopB(time)}>设置 B · {loopB === null ? "终点" : formatTime(loopB)}</Button>
          <Button size="small" disabled={loopA === null} onClick={() => { setLoopA(null); setLoopB(null); }}>清除循环</Button>
          {loopA !== null && loopB !== null && <Chip size="small" label="A–B 循环练唱" color="secondary" />}
        </Stack>
        {error && (
          <Alert severity="warning" sx={{ mt: 1 }} onClose={() => setError("")}>
            {error}
          </Alert>
        )}
      </div>
      {!compact && <OutputControls asset={asset} clock={clock} />}
    </div>
  );
}

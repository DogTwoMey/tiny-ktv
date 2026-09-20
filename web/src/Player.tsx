import { useEffect, useRef, useState, type CSSProperties } from "react";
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
import {
  activeCue,
  cueText,
  formatTime,
  progress,
  timedTokens,
} from "./lyrics";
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
  const audition = useRef<HTMLAudioElement>(null);
  const lyricTime = time - settings.lyric_offset;
  const cues = project?.cues || [];
  const index = activeCue(cues, lyricTime);
  const cue = cues[index];
  const next =
    cues[
      index >= 0 ? index + 1 : cues.findIndex((item) => item.start > lyricTime)
    ];
  const style = project?.subtitle_style;
  const mode = style?.mode || "karaoke";
  const size = style?.font_size || settings.lyric_font_size;
  const color = style?.color || settings.lyric_color;

  useEffect(() => {
    setTime(0);
    setPlaying(false);
    setError("");
    setOriginal(false);
  }, [asset.id]);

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
  }, [volume, rate, original, asset.id]);

  useEffect(() => {
    const media = video.current;
    if (!media) return;
    let frame = 0;
    const tick = () => {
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
  }, [playing, original, onTime]);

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
  }, [playing, original]);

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
          key={asset.id}
          ref={video}
          src={mediaUrl(asset.id)}
          playsInline
          autoPlay={autoPlay}
          onPlay={() => setPlaying(true)}
          onPause={() => setPlaying(false)}
          onLoadedMetadata={(event) =>
            setDuration(event.currentTarget.duration)
          }
          onTimeUpdate={(event) => {
            setTime(event.currentTarget.currentTime);
            onTime?.(event.currentTarget.currentTime);
          }}
          onEnded={() => {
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
        {project && (
          <div
            className="lyric-overlay"
            style={
              {
                "--lyric-color": color,
                "--lyric-size": `${size / 48}em`,
              } as CSSProperties
            }
            aria-live="off"
          >
            {cue ? (
              <div className="current-lyric">
                {mode === "karaoke" && cue.words?.length ? (
                  timedTokens(cue, lyricTime).map((token, i) => {
                    const base = token.pieces.map((piece, j) => (
                      <span
                        key={j}
                        className="timed-word"
                        style={
                          { "--fill": `${piece.fill * 100}%` } as CSSProperties
                        }
                      >
                        {piece.text}
                      </span>
                    ));
                    return token.ruby ? (
                      <ruby key={i}>
                        {base}
                        <rt>{token.ruby}</rt>
                      </ruby>
                    ) : (
                      <span key={i}>{base}</span>
                    );
                  })
                ) : (
                  <span
                    className={mode === "sweep" ? "timed-word" : ""}
                    style={
                      {
                        "--fill": `${progress(cue.start, cue.end, lyricTime) * 100}%`,
                      } as CSSProperties
                    }
                  >
                    {cue.tokens.map((token, i) =>
                      token.ruby ? (
                        <ruby key={i}>
                          {token.text}
                          <rt>{token.ruby}</rt>
                        </ruby>
                      ) : (
                        <span key={i}>{token.text}</span>
                      ),
                    )}
                  </span>
                )}
              </div>
            ) : (
              <div className="current-lyric lyric-wait">
                {style?.countdown && next && next.start - lyricTime <= 5
                  ? `${Math.ceil(next.start - lyricTime)} · 准备开唱`
                  : "♪"}
              </div>
            )}
            {(style?.next_line ?? settings.show_next_line) && next && (
              <div className="next-lyric">{cueText(next)}</div>
            )}
          </div>
        )}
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
              {[0.75, 1, 1.25].map((value) => (
                <MenuItem key={value} value={value}>
                  {value}×
                </MenuItem>
              ))}
            </Select>
          </Stack>
        </Stack>
        {error && (
          <Alert severity="warning" sx={{ mt: 1 }} onClose={() => setError("")}>
            {error}
          </Alert>
        )}
      </div>
    </div>
  );
}

import { useEffect, useRef, useState } from "react";
import LyricOverlay from "./LyricOverlay";
import type { Asset, PlaybackClock, Project, Settings } from "./types";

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
  presentation_warning?: string;
  count_in_seconds?: number;
}

// Advance receiver playback only within the active sender heartbeat window.
export function outputTime(state: OutputState, elapsed: number, offset = 0) {
  const adjustment = Number.isFinite(offset) ? Math.max(-2, Math.min(2, offset)) : 0;
  if (!state.playing || state.stale) {
    return Math.max(0, Math.min(state.project?.duration ?? Infinity, state.time + adjustment));
  }
  const remaining = Math.max(0, 10 - (state.server_time - state.updated_at));
  const time = state.time + Math.max(0, Math.min(elapsed, remaining)) * state.rate;
  return Math.max(0, Math.min(state.project?.duration ?? Infinity, time + adjustment));
}

export default function OutputReceiver() {
  const params = new URLSearchParams(location.search);
  const ticket = params.get("output") || "";
  const overlay = params.get("overlay") === "1";
  const [state, setState] = useState<OutputState>();
  const [time, setTime] = useState(0);
  const [error, setError] = useState("");
  const [muted, setMuted] = useState(params.get("audio") !== "1");
  const [controls, setControls] = useState(true);
  const [offset, setOffset] = useState(0);
  const [lyricOffset, setLyricOffset] = useState(0);
  const [latencyMs, setLatencyMs] = useState(0);
  const [driftMs, setDriftMs] = useState(0);
  const [mediaReady, setMediaReady] = useState(false);
  const [needsPlayback, setNeedsPlayback] = useState(false);
  const blocked = useRef(false);
  const video = useRef<HTMLVideoElement>(null);
  const snapshot = useRef<{ state: OutputState; received: number } | null>(null);

  useEffect(() => {
    document.documentElement.dataset.output = overlay ? "overlay" : "stage";
    return () => {
      delete document.documentElement.dataset.output;
    };
  }, [overlay]);

  useEffect(() => {
    let active = true;
    let pending = false;
    const poll = async () => {
      if (pending) return;
      pending = true;
      try {
        const sent = performance.now();
        const response = await fetch(`/api/output/${encodeURIComponent(ticket)}/state`, { cache: "no-store" });
        if (!response.ok) {
          if (active && [401, 404].includes(response.status)) {
            snapshot.current = null;
            video.current?.pause();
            setState(undefined);
          }
          throw new Error(
            response.status === 404 || response.status === 401
              ? "输出链接已停止或过期，请从工作室重新创建。"
              : "舞台连接暂时中断。",
          );
        }
        const value = (await response.json()) as OutputState;
        if (active) {
          const received = performance.now();
          const rtt = received - sent;
          snapshot.current = { state: value, received: received - rtt / 2 };
          setLatencyMs(Math.round(rtt));
          if (video.current) {
            setDriftMs(Math.round((video.current.currentTime - outputTime(value, rtt / 2000, offset)) * 1000));
          }
          setState(value);
          setError("");
        }
      } catch (cause) {
        if (active) setError((cause as Error).message);
      } finally {
        pending = false;
      }
    };
    void poll();
    const timer = setInterval(() => void poll(), 1000);
    let frame = 0;
    const tick = () => {
      const value = snapshot.current;
      if (value) {
        const position = outputTime(value.state, (performance.now() - value.received) / 1000, offset);
        setTime(position);
        const media = video.current;
        if (media && media.readyState >= 1) {
          if (Math.abs(media.currentTime - position) > 0.3) media.currentTime = position;
          media.playbackRate = value.state.rate;
          const stale =
            (performance.now() - value.received) / 1000 + value.state.server_time - value.state.updated_at >= 10;
          if (value.state.playing && !value.state.stale && !stale) {
            if (media.paused && !blocked.current) {
              void media.play().catch(() => {
                blocked.current = true;
                setNeedsPlayback(true);
              });
            }
          } else if (!media.paused) {
            media.pause();
          }
        }
      }
      frame = requestAnimationFrame(tick);
    };
    frame = requestAnimationFrame(tick);
    return () => {
      active = false;
      clearInterval(timer);
      cancelAnimationFrame(frame);
    };
  }, [ticket, offset]);

  useEffect(() => {
    const timer = setTimeout(() => setControls(false), 4000);
    return () => clearTimeout(timer);
  }, [controls]);

  return (
    <div className={`output-receiver ${overlay ? "transparent" : ""}`} onPointerMove={() => setControls(true)}>
      {!overlay && state && (
        <video
          key={`${state.asset.id}-${state.media_revision || ""}`}
          ref={video}
          src={`/api/output/${encodeURIComponent(ticket)}/media?asset=${encodeURIComponent(
            state.asset.id,
          )}&revision=${encodeURIComponent(state.media_revision || "")}`}
          muted={muted}
          playsInline
          onLoadedMetadata={() => setMediaReady(true)}
          onWaiting={() => setMediaReady(false)}
          onCanPlay={() => setMediaReady(true)}
          onError={() => setError("接收端不能播放此媒体，请检查浏览器编码支持。")}
        />
      )}
      {state?.project && time >= (state.count_in_seconds ?? 0) && (
        <LyricOverlay
          project={state.project}
          settings={state.settings}
          time={Math.max(0, time + lyricOffset)}
          fontUrl={`/api/output/${encodeURIComponent(ticket)}/font`}
        />
      )}
      {!overlay && controls && (
        <div className="receiver-tools">
          <button onClick={() => setMuted(!muted)}>{muted ? "开启声音" : "静音"}</button>
          <button
            onClick={() => {
              if (document.fullscreenElement) void document.exitFullscreen();
              else {
                void document.documentElement
                  .requestFullscreen()
                  .catch(() => setError("请使用浏览器全屏或将窗口移动到投影屏。"));
              }
            }}
          >
            全屏
          </button>
          <button onClick={() => setControls(false)}>隐藏控制</button>
          <span role="status">
            {error
              ? "连接中断，正在重连"
              : needsPlayback
                ? "等待允许播放"
                : state?.stale
                  ? "控制端已断连"
                  : mediaReady
                    ? "输出就绪"
                    : "媒体载入中"}{" "}
            · 往返 {latencyMs} ms · 校正前偏移 {driftMs} ms
          </span>
          <label>
            音画偏移（秒）
            <input
              type="number"
              min={-2}
              max={2}
              step={0.05}
              value={offset}
              onChange={(e) => setOffset(Math.max(-2, Math.min(2, Number(e.target.value) || 0)))}
            />
          </label>
          <label>
            歌词偏移（秒）
            <input
              type="number"
              min={-2}
              max={2}
              step={0.05}
              value={lyricOffset}
              onChange={(e) => setLyricOffset(Math.max(-2, Math.min(2, Number(e.target.value) || 0)))}
            />
          </label>
        </div>
      )}
      {needsPlayback && !overlay && (
        <div className="output-error">
          <button
            onClick={async () => {
              try {
                await video.current?.play();
                blocked.current = false;
                setNeedsPlayback(false);
              } catch {
                setError("请允许浏览器播放，或先启用静音。");
              }
            }}
          >
            允许播放舞台
          </button>
        </div>
      )}
      {error && (
        <div className="output-error" role="alert">
          {error}
        </div>
      )}
      {state?.presentation_warning && (
        <div className="output-error" role="status">
          {state.presentation_warning}
        </div>
      )}
      {!state && !error && <div className="output-error">正在连接舞台…</div>}
    </div>
  );
}

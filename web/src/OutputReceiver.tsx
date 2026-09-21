import { useEffect, useRef, useState } from "react";
import LyricOverlay from "./LyricOverlay";
import { outputTime, type OutputState } from "./output";

export default function OutputReceiver() {
  const params = new URLSearchParams(location.search);
  const ticket = params.get("output") || "";
  const overlay = params.get("overlay") === "1";
  const [state, setState] = useState<OutputState>();
  const [time, setTime] = useState(0);
  const [error, setError] = useState("");
  const [muted, setMuted] = useState(params.get("audio") !== "1");
  const [controls, setControls] = useState(true);
  const video = useRef<HTMLVideoElement>(null);
  const snapshot = useRef<{ state: OutputState; received: number } | null>(null);
  useEffect(() => {
    document.documentElement.dataset.output = overlay ? "overlay" : "stage";
    return () => { delete document.documentElement.dataset.output; };
  }, [overlay]);
  useEffect(() => {
    let active = true, pending = false;
    const poll = async () => {
      if (pending) return;
      pending = true;
      try {
        const response = await fetch(`/api/output/${encodeURIComponent(ticket)}/state`, { cache: "no-store" });
        if (!response.ok) {
          if (active && [401, 404].includes(response.status)) {
            snapshot.current = null;
            video.current?.pause();
            setState(undefined);
          }
          throw new Error(response.status === 404 || response.status === 401 ? "输出链接已停止或过期，请从工作室重新创建。" : "舞台连接暂时中断。");
        }
        const value = await response.json() as OutputState;
        if (active) { snapshot.current = { state: value, received: performance.now() }; setState(value); setError(""); }
      } catch (cause) { if (active) setError((cause as Error).message); }
      finally { pending = false; }
    };
    void poll();
    const timer = setInterval(() => void poll(), 1000);
    let frame = 0;
    const tick = () => {
      const value = snapshot.current;
      if (value) {
        const position = outputTime(value.state, (performance.now() - value.received) / 1000);
        setTime(position);
        const media = video.current;
        if (media && media.readyState >= 1) {
          if (Math.abs(media.currentTime - position) > .3) media.currentTime = position;
          media.playbackRate = value.state.rate;
          const stale = (performance.now() - value.received) / 1000 + value.state.server_time - value.state.updated_at >= 10;
          if (value.state.playing && !value.state.stale && !stale) {
            if (media.paused) void media.play().catch(() => { setMuted(true); });
          } else if (!media.paused) media.pause();
        }
      }
      frame = requestAnimationFrame(tick);
    };
    frame = requestAnimationFrame(tick);
    return () => { active = false; clearInterval(timer); cancelAnimationFrame(frame); };
  }, [ticket]);
  useEffect(() => {
    const timer = setTimeout(() => setControls(false), 4000);
    return () => clearTimeout(timer);
  }, [controls]);
  return <div className={`output-receiver ${overlay ? "transparent" : ""}`} onPointerMove={() => setControls(true)}>
    {!overlay && state && <video key={`${state.asset.id}-${state.media_revision || ""}`} ref={video} src={`/api/output/${encodeURIComponent(ticket)}/media?asset=${encodeURIComponent(state.asset.id)}&revision=${encodeURIComponent(state.media_revision || "")}`} muted={muted} playsInline autoPlay onError={() => setError("接收端不能播放此媒体，请检查浏览器编码支持。")} />}
    {state?.project && <LyricOverlay project={state.project} settings={state.settings} time={time} fontUrl={`/api/output/${encodeURIComponent(ticket)}/font`} />}
    {!overlay && controls && <div className="receiver-tools"><button onClick={() => setMuted(!muted)}>{muted ? "开启声音" : "静音"}</button><button onClick={() => {
      if (document.fullscreenElement) void document.exitFullscreen();
      else void document.documentElement.requestFullscreen().catch(() => setError("请使用浏览器全屏或将窗口移动到投影屏。"));
    }}>全屏</button><button onClick={() => setControls(false)}>隐藏控制</button></div>}
    {error && <div className="output-error" role="alert">{error}</div>}
    {!state && !error && <div className="output-error">正在连接舞台…</div>}
  </div>;
}

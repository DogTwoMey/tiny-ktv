import { useEffect, useState } from "react";
import { api } from "./api";

export default function Waveform({ assetId, time, onSeek, source, revision }: { assetId: string; time: number; onSeek: (time: number) => void; source?: "harmony"; revision?: string }) {
  const [wave, setWave] = useState<{ duration: number; peaks: number[] }>();
  const [status, setStatus] = useState<"loading" | "ready" | "empty" | "error">("loading");
  const [retry, setRetry] = useState(0);
  useEffect(() => {
    let active = true;
    setWave(undefined); setStatus("loading");
    const query = new URLSearchParams({ bins: "800", ...(source ? { source, revision: revision || "" } : {}) });
    void api<{ duration: number; peaks: number[] }>(`/assets/${assetId}/waveform?${query}`).then(value => {
      if (active) { setWave(value); setStatus(value.peaks.length && value.duration ? "ready" : "empty"); }
    }).catch(() => { if (active) setStatus("error"); });
    return () => { active = false; };
  }, [assetId, source, revision, retry]);
  if (status !== "ready" || !wave) return <div className="audio-waveform waveform-status" role="status" aria-busy={status === "loading"}>
    {status === "loading" ? "正在读取波形…" : status === "error" ? "波形暂不可用，仍可播放音频。" : "此音轨没有可显示的波形。"}
    {status === "error" && <button onClick={() => setRetry(value => value + 1)}>重试波形</button>}
  </div>;
  return <div className="audio-waveform" role="slider" tabIndex={0} aria-label="音频波形定位" aria-valuemin={0} aria-valuemax={wave.duration} aria-valuenow={Math.min(time, wave.duration)} onPointerDown={event => {
    const bounds = event.currentTarget.getBoundingClientRect();
    onSeek(Math.max(0, Math.min(wave.duration, (event.clientX - bounds.left) / bounds.width * wave.duration)));
  }} onKeyDown={event => {
    const target = event.key === "ArrowRight" ? time + .1 : event.key === "ArrowLeft" ? time - .1 : event.key === "Home" ? 0 : event.key === "End" ? wave.duration : null;
    if (target !== null) { event.preventDefault(); onSeek(Math.max(0, Math.min(wave.duration, target))); }
  }}>
    <svg viewBox={`0 0 ${wave.peaks.length} 64`} preserveAspectRatio="none" aria-hidden="true">
      <path d={wave.peaks.map((peak, index) => `M${index} ${32 - Math.max(1, peak * 30)}v${Math.max(2, peak * 60)}`).join(" ")} />
      <line x1={time / wave.duration * wave.peaks.length} x2={time / wave.duration * wave.peaks.length} y1={0} y2={64} />
    </svg>
  </div>;
}

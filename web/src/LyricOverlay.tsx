import { useEffect, useState, type CSSProperties } from "react";
import { readToken } from "./api";
import { activeCues, cueText, progress, roleColors, roleLabels, timedTokens } from "./lyrics";
import type { Cue, Project, Settings } from "./types";
import "./lyrics.css";

interface Props {
  project: Project;
  settings: Settings;
  time: number;
  fontUrl?: string;
}

// Use the media clock for every singer lane, including simultaneous duet lines.
export default function LyricOverlay({ project, settings, time, fontUrl }: Props) {
  const lyricTime = time - settings.lyric_offset;
  const active = activeCues(project.cues, lyricTime);
  const next = project.cues.find(cue => cue.start > lyricTime);
  const style = project.subtitle_style;
  const family = style?.font_family || "";
  const [loadedFamily, setLoadedFamily] = useState("");
  useEffect(() => {
    let cancelled = false;
    let face: FontFace | undefined;
    setLoadedFamily("");
    if (!family) return;
    const token = readToken();
    void fetch(fontUrl || `/api/fonts/${encodeURIComponent(family)}`, {
      headers: token && !fontUrl ? { Authorization: `Bearer ${token}` } : {},
    }).then(response => {
      if (!response.ok) throw new Error("字体不可读取");
      return response.arrayBuffer();
    }).then(async data => {
      face = await new FontFace(`BiliKTV ${family}`, data).load();
      if (!cancelled) {
        document.fonts.add(face);
        setLoadedFamily(`BiliKTV ${family}`);
      }
    }).catch(() => { /* Installed families remain available as a local fallback. */ });
    return () => {
      cancelled = true;
      if (face) document.fonts.delete(face);
    };
  }, [family, fontUrl]);

  const renderCue = (cue: Cue) => {
    const role = cue.role || "lead";
    const mode = style?.mode || "karaoke";
    const color = roleColors[role] || style?.color || settings.lyric_color;
    return <div key={`${cue.start}-${role}`} className={`current-lyric singer-${role}`} style={{ "--lyric-color": color } as CSSProperties}>
      {role !== "lead" && <span className="singer-label" style={{ color }}>{roleLabels[role]}</span>}
      {mode === "karaoke" && cue.words?.length ? timedTokens(cue, lyricTime).map((token, i) => {
        const text = token.pieces.map((piece, j) => <span key={j} className="timed-word" style={{ "--fill": `${piece.fill * 100}%` } as CSSProperties}>{piece.text}</span>);
        return token.ruby ? <ruby key={i}>{text}<rt>{token.ruby}</rt></ruby> : <span key={i}>{text}</span>;
      }) : <span className={mode === "sweep" ? "timed-word" : ""} style={{ "--fill": `${progress(cue.start, cue.end, lyricTime) * 100}%`, color: mode !== "sweep" && role !== "lead" ? color : undefined } as CSSProperties}>
        {cue.tokens.map((token, i) => token.ruby ? <ruby key={i}>{token.text}<rt>{token.ruby}</rt></ruby> : <span key={i}>{token.text}</span>)}
      </span>}
    </div>;
  };
  return <div className="lyric-overlay singer-overlay" aria-live="off" style={{
    "--lyric-size": `${(style?.font_size || settings.lyric_font_size) / 48}em`,
    bottom: `${(style?.bottom || 110) / 720 * 100}%`,
    fontFamily: family ? `"${(loadedFamily || family).replaceAll('"', '')}", sans-serif` : undefined,
  } as CSSProperties}>
    {active.length ? active.map(renderCue) : <div className="current-lyric lyric-wait">{style?.countdown && next && next.start - lyricTime <= 3 ? `${Math.ceil(next.start - lyricTime)} · 准备开唱` : "♪"}</div>}
    {(style?.next_line ?? settings.show_next_line) && active.length < 2 && next && next.start - lyricTime <= 3 && <div className="next-lyric">{next.tokens.map((token, i) => token.ruby ? <ruby key={i}>{token.text}<rt>{token.ruby}</rt></ruby> : <span key={i}>{token.text}</span>)}</div>}
    <span className="lyric-accessible">{active.map(cueText).join(" / ")}</span>
  </div>;
}

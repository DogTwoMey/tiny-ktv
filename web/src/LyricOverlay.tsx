import { useEffect, useState, type CSSProperties } from "react";
import { readToken } from "./api";
import { activeCues, cueText, progress, singerLabel, singerTimelineColor, timedTokens } from "./lyrics";
import type { Cue, Project, Settings } from "./types";
import { chordLabel, type SongHarmony } from "./musicTheory";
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
  const split = (style?.layout ?? "ktv") === "ktv";
  const nextIndex = next ? project.cues.indexOf(next) : -1;
  const previousEnd = nextIndex > 0 ? Math.max(...project.cues.slice(0, nextIndex).map(cue => cue.end)) : 0;
  const timeToNext = next ? next.start - lyricTime : Infinity;
  const gapCountdown = !!style?.countdown && !active.length && nextIndex > 0 && !!next &&
    next.start - previousEnd > 20 && 0 < timeToNext && timeToNext <= 3;
  const showNext = !!style?.next_line && active.length < 2 && next &&
    (next.start - lyricTime <= 3 || split && active.length > 0);
  const chords = (project.harmony as { analysis?: SongHarmony } | undefined)?.analysis?.segments || [];
  const chord = style?.show_chords ? chords.find(segment => segment.start <= lyricTime && lyricTime < segment.end && segment.quality !== "N") : undefined;
  const family = style?.font_family || "";
  const cueSide = (cue: Cue) => split
    ? project.cues.indexOf(cue) % 2 ? "right" : "left"
    : cue.role === "male" ? "left" : cue.role === "female" ? "right"
      : project.cues.indexOf(cue) % 2 ? "right" : "left";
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
    const mode = style?.mode || "static";
    const color = role === "lead" && !project.role_colors?.lead
      ? style?.color || "#FFD54F" : singerTimelineColor(cue, project);
    const side = cueSide(cue);
    return <div key={`${cue.start}-${role}`} className={`current-lyric singer-${role} lyric-side-${side}`} style={{ "--lyric-color": color } as CSSProperties}>
      {chord && <span className="lyric-chord">{chordLabel(chord)}</span>}
      {role !== "lead" && <span className="singer-label" style={{ color }}>{singerLabel(cue, project)}</span>}
      {mode === "karaoke" && cue.words?.length ? timedTokens(cue, lyricTime).map((token, i) => {
        const text = token.pieces.map((piece, j) => <span key={j} className="timed-word" style={{ "--fill": `${piece.fill * 100}%` } as CSSProperties}>{piece.text}</span>);
        return token.ruby ? <ruby key={i}>{text}<rt>{token.ruby}</rt></ruby> : <span key={i}>{text}</span>;
      }) : <span className={mode === "sweep" ? "timed-word" : ""} style={{ "--fill": `${progress(cue.start, cue.end, lyricTime) * 100}%`, color: mode !== "sweep" && role !== "lead" ? color : undefined } as CSSProperties}>
        {cue.tokens.map((token, i) => token.ruby ? <ruby key={i}>{token.text}<rt>{token.ruby}</rt></ruby> : <span key={i}>{token.text}</span>)}
      </span>}
    </div>;
  };
  return <div className={`lyric-overlay singer-overlay ${split ? "ktv-split" : ""}`} aria-live="off" style={{
    "--lyric-size": `${(style?.font_size || 48) / 48}em`,
    bottom: `${(style?.bottom || 110) / 720 * 100}%`,
    fontFamily: family ? `"${(loadedFamily || family).replaceAll('"', '')}", sans-serif` : undefined,
  } as CSSProperties}>
    {active.length ? active.map(renderCue) : <div className="current-lyric lyric-wait">{gapCountdown ? <span className="lyric-countdown" style={{ color: style?.color || "#FFD54F" }}>{Array(Math.ceil(timeToNext)).fill("●").join(" ")}</span> : "♪"}</div>}
    {showNext && <div className={`next-lyric lyric-side-${cueSide(next)}`} style={split ? { maxWidth: "82%" } : undefined}>
      {next.role && next.role !== "lead" && <span className="next-singer-label">{singerLabel(next, project)}</span>}
      {next.tokens.map((token, i) => token.ruby ? <ruby key={i}>{token.text}<rt>{token.ruby}</rt></ruby> : <span key={i}>{token.text}</span>)}
    </div>}
    <span className="lyric-accessible">{active.map(cueText).join(" / ")}</span>
  </div>;
}

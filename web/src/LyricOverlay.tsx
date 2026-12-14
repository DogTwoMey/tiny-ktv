import { useEffect, useState, type CSSProperties } from "react";
import { readToken } from "./api";
import { activeCues, cueText, isHarmonyCue, lyricHighlightColor, progress, singerLabel, timedTokens } from "./lyrics";
import type { Cue, Project, Settings } from "./types";
import { chordLabel, type ChordQuality } from "./musicTheory";
import "./lyrics.css";

interface Props {
  project: Project;
  settings: Settings;
  time: number;
  fontUrl?: string;
}

export const HARMONY_LEAD_SECONDS = 2.0;

// Use the media clock for every singer lane, with harmony cues pre-appearing and singing on a centered upper tier.
export default function LyricOverlay({ project, settings, time, fontUrl }: Props) {
  const lyricTime = time - settings.lyric_offset;
  const style = project.subtitle_style;
  const active = activeCues(project.cues, lyricTime);
  const harmonyActive = active.filter(isHarmonyCue);
  const mainActive = active.filter(cue => !isHarmonyCue(cue));
  const harmonyCues = project.cues.filter(isHarmonyCue);
  const regularCues = project.cues.filter(cue => !isHarmonyCue(cue));

  const upcomingHarmony = (() => {
    if (harmonyActive.length) return [];
    const idx = harmonyCues.findIndex(
      cue => cue.start > lyricTime && !(cue.alignment?.estimated && cue.end - cue.start < 0.5),
    );
    if (idx < 0) return [];
    const candidate = harmonyCues[idx];
    const prevEnd = idx > 0 ? harmonyCues[idx - 1].end : 0;
    const leadStart = Math.max(0, prevEnd, candidate.start - HARMONY_LEAD_SECONDS);
    return lyricTime >= leadStart ? [candidate] : [];
  })();
  const harmonyEntries = [
    ...harmonyActive.map(cue => ({ cue, upcoming: false })),
    ...upcomingHarmony.map(cue => ({ cue, upcoming: true })),
  ];

  const nextPool = regularCues.length ? regularCues : project.cues;
  const next = nextPool.find(cue => cue.start > lyricTime);
  const split = (style?.layout ?? "ktv") === "ktv";
  const nextIndex = next ? project.cues.indexOf(next) : -1;
  const previousEnd = nextIndex > 0 ? Math.max(...project.cues.slice(0, nextIndex).map(cue => cue.end)) : 0;
  const timeToNext = next ? next.start - lyricTime : Infinity;
  const gapCountdown = !!style?.countdown && !active.length && !harmonyEntries.length && nextIndex > 0 && !!next &&
    next.start - previousEnd > 20 && 0 < timeToNext && timeToNext <= 3;
  const showNext = !!style?.next_line && mainActive.length < 2 && !!next && !isHarmonyCue(next) &&
    (next.start - lyricTime <= 3 || split && mainActive.length > 0);
  const chords = project.harmony?.analysis?.segments || [];
  const rawChord = style?.show_chords ? chords.find(segment => segment.start <= lyricTime && lyricTime < segment.end && segment.quality !== "N") : undefined;
  const chord = rawChord ? { ...rawChord, quality: rawChord.quality as ChordQuality } : undefined;
  const family = style?.font_family || "";
  const cueSide = (cue: Cue) => {
    if (isHarmonyCue(cue)) return "center";
    const regIdx = regularCues.indexOf(cue);
    const idx = regIdx >= 0 ? regIdx : project.cues.indexOf(cue);
    return split
      ? idx % 2 ? "right" : "left"
      : cue.role === "male" ? "left" : cue.role === "female" ? "right"
        : idx % 2 ? "right" : "left";
  };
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
      face = await new FontFace(`tiny-ktv ${family}`, data).load();
      if (!cancelled) {
        document.fonts.add(face);
        setLoadedFamily(`tiny-ktv ${family}`);
      }
    }).catch(() => { /* Installed families remain available as a local fallback. */ });
    return () => {
      cancelled = true;
      if (face) document.fonts.delete(face);
    };
  }, [family, fontUrl]);

  const renderCue = (cue: Cue, upcoming = false) => {
    const harmony = isHarmonyCue(cue);
    const role = cue.role || "lead";
    const mode = style?.mode || "static";
    const color = lyricHighlightColor(cue, project);
    const side = cueSide(cue);
    const rowClass = harmony
      ? `current-lyric harmony-lyric lyric-side-${side} ${upcoming ? "harmony-upcoming" : "harmony-active"}`
      : `current-lyric singer-${role} lyric-side-${side}`;
    return <div key={`${cue.start}-${harmony ? "harmony" : role}`} className={rowClass} style={{ "--lyric-color": color } as CSSProperties}>
      {!harmony && chord && <span className="lyric-chord">{chordLabel(chord)}</span>}
      {(harmony || role !== "lead") && (
        <span className={`singer-label${harmony ? " harmony-label" : ""}`} style={{ color: upcoming ? undefined : color }}>
          {singerLabel(cue, project)}
        </span>
      )}
      {!upcoming && mode === "karaoke" && cue.words?.length ? timedTokens(cue, lyricTime).map((token, i) => {
        const text = token.pieces.map((piece, j) => <span key={j} className="timed-word" style={{ "--fill": `${piece.fill * 100}%` } as CSSProperties}>{piece.text}</span>);
        return token.ruby ? <ruby key={i}>{text}<rt>{token.ruby}</rt></ruby> : <span key={i}>{text}</span>;
      }) : <span className={!upcoming && mode === "sweep" ? "timed-word" : ""} style={{ "--fill": `${(upcoming ? 0 : progress(cue.start, cue.end, lyricTime)) * 100}%`, color: !upcoming && mode !== "sweep" && (harmony || role !== "lead") ? color : undefined } as CSSProperties}>
        {cue.tokens.map((token, i) => token.ruby ? <ruby key={i}>{token.text}<rt>{token.ruby}</rt></ruby> : <span key={i}>{token.text}</span>)}
      </span>}
    </div>;
  };
  return <div className={`lyric-overlay singer-overlay ${split ? "ktv-split" : ""}`} aria-live="off" style={{
    "--lyric-size": `${(style?.font_size || 48) / 48}em`,
    bottom: `${(style?.bottom || 110) / 720 * 100}%`,
    fontFamily: family ? `"${(loadedFamily || family).replaceAll('"', '')}", sans-serif` : undefined,
  } as CSSProperties}>
    {harmonyEntries.length > 0 && (
      <div className="harmony-tier">
        {harmonyEntries.map(({ cue, upcoming }) => renderCue(cue, upcoming))}
      </div>
    )}
    {mainActive.length ? mainActive.map(cue => renderCue(cue)) : harmonyEntries.length > 0 ? (
      <div className="current-lyric harmony-main-spacer" aria-hidden="true" />
    ) : (
      <div className="current-lyric lyric-wait">
        {gapCountdown ? <span className="lyric-countdown" style={{ color: style?.color || "#FFD54F" }}>{Array(Math.ceil(timeToNext)).fill("●").join(" ")}</span> : "♪"}
      </div>
    )}
    {showNext && <div className={`next-lyric lyric-side-${cueSide(next)}`} style={split ? { maxWidth: "82%" } : undefined}>
      {next.role && next.role !== "lead" && <span className="next-singer-label">{singerLabel(next, project)}</span>}
      {next.tokens.map((token, i) => token.ruby ? <ruby key={i}>{token.text}<rt>{token.ruby}</rt></ruby> : <span key={i}>{token.text}</span>)}
    </div>}
    <span className="lyric-accessible">{[...harmonyActive, ...mainActive].map(cueText).join(" / ")}</span>
  </div>;
}

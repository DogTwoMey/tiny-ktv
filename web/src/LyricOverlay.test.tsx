import { expect, it } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";
import LyricOverlay from "./LyricOverlay";
import { defaults, type Project } from "./types";

it("places each approaching KTV line across from the current line", () => {
  const project: Project = {
    version: 1, title: "Alternating", language: "zh", video: "video.mp4", audio: "audio.wav",
    duration: 12, key: 0,
    subtitle_style: { mode: "static", layout: "ktv", font_size: 48, color: "#FFD54F",
      bottom: 110, next_line: true, countdown: false },
    singers: { "male-1": { display_name: "男声甲" }, "male-2": { display_name: "男声乙" } },
    cues: [
      { start: 1, end: 3, role: "male", singer_id: "male-1", tokens: [{ text: "第一句", ruby: "" }], reviewed: true },
      { start: 8, end: 9, role: "male", singer_id: "male-2", tokens: [{ text: "第二句", ruby: "" }], reviewed: true },
      { start: 10, end: 11, role: "female", tokens: [{ text: "第三句", ruby: "" }], reviewed: true },
    ],
  };
  const first = renderToStaticMarkup(<LyricOverlay project={project} settings={defaults} time={1.5} />);
  expect(first).toContain('current-lyric singer-male lyric-side-left');
  expect(first).toContain('next-lyric lyric-side-right');
  expect(first).toContain('next-singer-label">男声乙</span>');
  const gap = renderToStaticMarkup(<LyricOverlay project={project} settings={defaults} time={3.5} />);
  expect(gap).not.toContain("next-lyric");
  const second = renderToStaticMarkup(<LyricOverlay project={project} settings={defaults} time={8.5} />);
  expect(second).toContain('current-lyric singer-male lyric-side-right');
  expect(second).toContain('next-lyric lyric-side-left');
  project.subtitle_style!.layout = "center";
  const centered = renderToStaticMarkup(<LyricOverlay project={project} settings={defaults} time={1.5} />);
  expect(centered).not.toContain("next-lyric");
});

it("shows a three-dot cue only before a line after a long instrumental gap", () => {
  const project: Project = {
    version: 1, title: "Interlude", language: "zh", video: "video.mp4", audio: "audio.wav",
    duration: 50, key: 0,
    subtitle_style: { mode: "static", font_size: 48, color: "#FFD54F",
      bottom: 110, next_line: true, countdown: true },
    cues: [
      { start: 1, end: 3, tokens: [{ text: "第一句", ruby: "" }], reviewed: true },
      { start: 24, end: 26, tokens: [{ text: "第二句", ruby: "" }], reviewed: true },
    ],
  };
  const frame = (time: number) => renderToStaticMarkup(<LyricOverlay project={project} settings={defaults} time={time} />);
  expect(frame(1.5)).toContain("ktv-split");
  expect(frame(20)).not.toContain("lyric-countdown");
  expect(frame(21.2)).toContain("● ● ●");
  expect(frame(22.2)).toContain("● ●");
  expect(frame(23.2)).toContain("●</span>");
  expect(frame(24)).not.toContain("lyric-countdown");
  project.cues[1].start = 23;
  expect(frame(20.2)).not.toContain("lyric-countdown");
  project.cues[0].start = 30;
  project.cues[0].end = 32;
  project.cues.splice(1);
  expect(frame(28)).not.toContain("lyric-countdown");
});

it("uses the configured singer and duet colors across playback lines", () => {
  const project: Project = {
    version: 1, title: "Voices", language: "zh", video: "video.mp4", audio: "audio.wav",
    duration: 8, key: 0,
    singers: { "male-1": { display_name: "演唱者甲", color: "#123456" } },
    role_colors: { duet: "#654321" },
    cues: [
      { start: 1, end: 3, role: "male", singer_id: "male-1", tokens: [{ text: "甲", ruby: "" }], reviewed: true },
      { start: 4, end: 6, role: "duet", tokens: [{ text: "合唱", ruby: "" }], reviewed: true },
    ],
  };
  expect(renderToStaticMarkup(<LyricOverlay project={project} settings={defaults} time={2} />))
    .toContain("--lyric-color:#123456");
  expect(renderToStaticMarkup(<LyricOverlay project={project} settings={defaults} time={5} />))
    .toContain("--lyric-color:#654321");
});

it("uses export defaults for projects without a stored lyric style", () => {
  const project: Project = {
    version: 1, title: "Legacy", language: "zh", video: "video.mp4", audio: "audio.wav",
    duration: 8, key: 0,
    cues: [
      { start: 1, end: 3, tokens: [{ text: "第一句", ruby: "" }], words: [{ text: "第一句", start: 1, end: 3 }], reviewed: true },
      { start: 4, end: 6, tokens: [{ text: "第二句", ruby: "" }], reviewed: true },
    ],
  };
  const frame = renderToStaticMarkup(<LyricOverlay project={project} settings={defaults} time={2} />);
  expect(frame).toContain("ktv-split");
  expect(frame).not.toContain("timed-word");
  expect(frame).not.toContain("next-lyric");
});

it("renders saved Japanese readings during karaoke playback in a mixed-language project", () => {
  const project: Project = {
    version: 1, title: "Reading", language: "zh", video: "video.mp4", audio: "audio.wav",
    duration: 8, key: 0, subtitle_style: { mode: "karaoke", font_size: 48, color: "#FFD54F",
      bottom: 110, next_line: false, countdown: false },
    cues: [{ start: 1, end: 3, tokens: [
      { text: "密", ruby: "ひそ" }, { text: "やかに", ruby: "" },
    ], words: [{ text: "密やかに", start: 1, end: 3 }], reviewed: false }],
  };
  const frame = renderToStaticMarkup(<LyricOverlay project={project} settings={defaults} time={2} />);
  expect(frame).toContain("<ruby><span");
  expect(frame).toContain("<rt>ひそ</rt></ruby>");
});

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
  expect(first).not.toContain("第二句");
  expect(first).not.toContain("男声乙");
  const gap = renderToStaticMarkup(<LyricOverlay project={project} settings={defaults} time={3.5} />);
  expect(gap).not.toContain("next-lyric");
  const preview = renderToStaticMarkup(<LyricOverlay project={project} settings={defaults} time={5} />);
  expect(preview).toContain('next-lyric lyric-side-right');
  expect(preview).toContain('next-singer-label">男声乙</span>');
  expect(preview).toContain("第二句");
  const second = renderToStaticMarkup(<LyricOverlay project={project} settings={defaults} time={8.5} />);
  expect(second).toContain('current-lyric singer-male lyric-side-right');
  expect(second).toContain('next-lyric lyric-side-left');
  project.cues[0].end = 5;
  const adjacent = renderToStaticMarkup(<LyricOverlay project={project} settings={defaults} time={1.5} />);
  expect(adjacent).toContain("第二句");
  project.subtitle_style!.layout = "center";
  const centered = renderToStaticMarkup(<LyricOverlay project={project} settings={defaults} time={1.5} />);
  expect(centered).not.toContain("next-lyric");
});

it("numbers only the voice part with multiple singers on current and upcoming lines", () => {
  const project: Project = {
    version: 1, title: "Duet", language: "zh", video: "video.mp4", audio: "audio.wav", duration: 8, key: 0,
    subtitle_style: { mode: "static", font_size: 48, color: "#FFD54F", bottom: 110, next_line: true, countdown: false },
    singers: { "male-1": { display_name: "男声 1" }, "female-3": { display_name: "女声 3" } },
    cues: [
      { start: 1, end: 3, role: "male", singer_id: "male-1", tokens: [{ text: "甲", ruby: "" }], reviewed: true },
      { start: 4, end: 6, role: "female", singer_id: "female-3", tokens: [{ text: "乙", ruby: "" }], reviewed: true },
    ],
  };
  const frame = () => renderToStaticMarkup(<LyricOverlay project={project} settings={defaults} time={2} />);
  const duet = frame();
  expect(duet).toContain(">男声</span>");
  expect(duet).toContain('next-singer-label">女声</span>');
  project.singers!["male-1"].display_name = "男声";
  project.singers!["male-2"] = { display_name: "阿明" };
  project.cues = [...project.cues, { ...project.cues[0], start: 6, end: 8, singer_id: "male-2" }];
  expect(frame()).toContain(">男声 1</span>");
  expect(frame()).toContain('next-singer-label">女声</span>');
});

it("hides automatic solo names on both KTV lines but retains custom names", () => {
  const project: Project = {
    version: 1, title: "Solo", language: "zh", video: "video.mp4", audio: "audio.wav", duration: 8, key: 0,
    subtitle_style: { mode: "static", font_size: 48, color: "#FFD54F", bottom: 110, next_line: true, countdown: false },
    singers: { "male-3": { display_name: "男声 3" }, "male-2": { display_name: "男声 2" } },
    cues: [1, 4].map(start => ({
      start, end: start + 2, role: "male", singer_id: "male-3", tokens: [{ text: "唱", ruby: "" }], reviewed: true,
    })),
  };
  const frame = () => renderToStaticMarkup(<LyricOverlay project={project} settings={defaults} time={2} />);
  expect(frame()).not.toContain("singer-label");
  project.singers!["male-3"].display_name = "男声";
  expect(frame()).not.toContain("singer-label");
  project.singers!["male-3"].display_name = "阿明";
  expect(frame().match(/阿明/g)).toHaveLength(2);
});

it("counts down to the opening lyric and shows its singer, reading and sweep on cue", () => {
  const project: Project = {
    version: 1, title: "Intro", language: "zh", video: "v", audio: "a", duration: 25, key: 0,
    subtitle_style: { mode: "sweep", font_size: 52, color: "#FFD54F", bottom: 110, next_line: true, countdown: true },
    singers: { "female-1": { display_name: "小雨" } },
    cues: [
      { start: 19, end: 21, role: "female", singer_id: "female-1", tokens: [{ text: "首句", ruby: "读音" }], reviewed: true },
      { start: 22, end: 24, tokens: [{ text: "下一句", ruby: "" }], reviewed: true },
    ],
  };
  const frame = (time: number) => renderToStaticMarkup(<LyricOverlay project={project} settings={defaults} time={time} />);
  for (const time of [0, 16, 18.99]) {
    expect(frame(time)).not.toMatch(/首句|读音|小雨|下一句|next-lyric|timed-word/);
  }
  expect(frame(0)).not.toContain("lyric-countdown");
  expect(frame(16)).toContain("● ● ●");
  expect(frame(17)).toContain("● ●</span>");
  expect(frame(18)).toContain("●</span>");
  const start = frame(19);
  expect(start).toContain("首句");
  expect(start).toContain("小雨");
  expect(start).toContain("<rt>读音</rt>");
  expect(start).toContain("timed-word");
  expect(start).toContain("下一句");
  expect(start).not.toContain("lyric-countdown");
  project.subtitle_style!.countdown = false;
  expect(frame(18)).not.toMatch(/lyric-countdown|首句|小雨/);
  project.subtitle_style!.countdown = true;
  project.cues[0].start = 0.1;
  expect(frame(0).match(/●/g)).toHaveLength(3);
});

it("repeats the three-dot cue after a long instrumental gap", () => {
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
  expect(frame(1.5)).not.toContain("第二句");
  expect(frame(20.99)).not.toContain("第二句");
  expect(frame(21)).toContain("第二句");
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
  expect(frame(28)).toContain("● ●</span>");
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

it("sweeps confirmed line-only lyrics across tokens without replacing real word timing", () => {
  const project: Project = {
    version: 1, title: "Progress", language: "en", video: "v", audio: "a", duration: 10, key: 0,
    subtitle_style: { mode: "karaoke", font_size: 48, color: "#8FB6C6", bottom: 110, next_line: true, countdown: true },
    cues: [{ start: 2, end: 6, reviewed: true, tokens: [{ text: "Go, ", ruby: "" }, { text: "up", ruby: "读" }] }],
  };
  const frame = (time: number) => renderToStaticMarkup(<LyricOverlay project={project} settings={defaults} time={time} />);
  expect(frame(1)).not.toContain("timed-word");
  const middle = frame(4.5);
  expect(middle).toContain('--fill:100%">o, </span>');
  expect(middle).toContain('--fill:50%">u</span>');
  expect(middle).toContain('--fill:0%">p</span><rt>读</rt>');
  const line = project.cues[0];
  expect(line.words).toBeUndefined();
  line.alignment = { estimated: true };
  expect(frame(4.5)).not.toContain("timed-word");
  delete line.alignment;
  line.timing_blocks = [{ text: "Go, ", start: 2, end: 3 }, { text: "up", start: 5, end: 6 }];
  expect(frame(4.5)).toContain('--fill:0%">up</span>');
  line.words = [{ text: "Go, ", start: 2, end: 3 }, { text: "up", start: 4, end: 6 }];
  expect(frame(4.5)).toContain('--fill:25%">up</span>');
  expect(frame(5.5)).toContain('--fill:75%">up</span>');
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

it("skips ultra-short estimated harmony placeholders when previewing the next KTV line", () => {
  const project: Project = {
    version: 1, title: "HarmonyPreview", language: "zh", video: "video.mp4", audio: "audio.wav",
    duration: 30, key: 0,
    subtitle_style: { mode: "static", layout: "ktv", font_size: 48, color: "#FFD54F",
      bottom: 110, next_line: true, countdown: false },
    cues: [
      { start: 20.46, end: 24.72, role: "female", tokens: [{ text: "进土壤 长成了愿望和新故乡", ruby: "" }], reviewed: false },
      { start: 24.72, end: 24.96, role: "female", tokens: [{ text: "(Bora sana, Bora sana)", ruby: "" }], reviewed: false,
        alignment: { uncertain: true, estimated: true, probability: 0 } },
      { start: 24.96, end: 26.56, role: "female", tokens: [{ text: "我的朋友", ruby: "" }], reviewed: false },
    ],
  };
  const frame = renderToStaticMarkup(<LyricOverlay project={project} settings={defaults} time={22.5} />);
  expect(frame).toContain("进土壤 长成了愿望和新故乡");
  expect(frame).toContain("我的朋友");
  expect(frame).not.toContain("(Bora sana, Bora sana)");
});

it("renders active harmony cues centered above alternating KTV lines and hides them at their exact end time", () => {
  const project: Project = {
    version: 1, title: "CenteredHarmony", language: "zh", video: "video.mp4", audio: "audio.wav",
    duration: 30, key: 0,
    subtitle_style: { mode: "static", layout: "ktv", font_size: 48, color: "#FFD54F",
      bottom: 110, next_line: true, countdown: false },
    cues: [
      { start: 20.46, end: 24.72, role: "female", tokens: [{ text: "进土壤 长成了愿望和新故乡", ruby: "" }], reviewed: true },
      { start: 22.72, end: 25.08, tokens: [{ text: "(Bora sana, Bora sana)", ruby: "" }], reviewed: true },
      { start: 25.2, end: 26.8, role: "female", tokens: [{ text: "我的朋友", ruby: "" }], reviewed: true },
    ],
  };
  const beforeLeadIn = renderToStaticMarkup(<LyricOverlay project={project} settings={defaults} time={20.5} />);
  expect(beforeLeadIn).not.toContain("(Bora sana, Bora sana)");

  const leadIn = renderToStaticMarkup(<LyricOverlay project={project} settings={defaults} time={21.2} />);
  expect(leadIn).toContain("harmony-tier");
  expect(leadIn).toContain("current-lyric harmony-lyric lyric-side-center harmony-upcoming");
  expect(leadIn).toContain("(Bora sana, Bora sana)");

  const duringBoth = renderToStaticMarkup(<LyricOverlay project={project} settings={defaults} time={23.5} />);
  expect(duringBoth).toContain("harmony-tier");
  expect(duringBoth).toContain("current-lyric harmony-lyric lyric-side-center harmony-active");
  expect(duringBoth).toContain("harmony-label\" style=\"color:#DFD2FF\">和声</span>");
  expect(duringBoth).toContain("current-lyric singer-female lyric-side-left");
  // Next regular line stays on the opposite right KTV side despite the intervening harmony cue at index 1
  expect(duringBoth).toContain("next-lyric lyric-side-right");
  expect(duringBoth).toContain("我的朋友");

  const tailOnly = renderToStaticMarkup(<LyricOverlay project={project} settings={defaults} time={24.9} />);
  expect(tailOnly).toContain("(Bora sana, Bora sana)");
  expect(tailOnly).toContain("harmony-main-spacer");
  expect(tailOnly).not.toContain("进土壤 长成了愿望和新故乡");

  const vanished = renderToStaticMarkup(<LyricOverlay project={project} settings={defaults} time={25.08} />);
  expect(vanished).not.toContain("(Bora sana, Bora sana)");
  expect(vanished).toContain("next-lyric lyric-side-right");
});

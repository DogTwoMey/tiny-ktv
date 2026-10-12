import type { Cue, LyricRole, Project, Token, Word } from "./types";

export const roleLabels: Record<LyricRole, string> = { lead: "主唱", male: "男声", female: "女声", duet: "合唱" };
export const roleColors: Record<LyricRole, string> = { lead: "", male: "#78C8FF", female: "#FF91C3", duet: "#C9A1FF" };

// Keep one singer's timeline color stable across edits and reloads.
export function singerTimelineColor(cue: Cue, project?: Pick<Project, "singers" | "role_colors">) {
  const role = cue.role || "lead";
  const configured = (cue.singer_id ? project?.singers?.[cue.singer_id]?.color : undefined) || project?.role_colors?.[role];
  if (configured) return configured;
  const palette = cue.role === "male" ? ["#78C8FF", "#69D5C5", "#9CAEFF", "#6CB7E6"]
    : cue.role === "female" ? ["#FF91C3", "#F4AD83", "#DCA5F0", "#F1BE77"] : null;
  if (!palette) return cue.role === "duet" ? "#C9A1FF" : "#B8CCD4";
  const number = Number(cue.singer_id?.split("-")[1] || 1);
  return palette[(number - 1) % palette.length];
}

export function lyricHighlightColor(cue: Cue, project: Pick<Project, "singers" | "role_colors" | "subtitle_style">) {
  return (cue.role || "lead") === "lead" && !project.role_colors?.lead
    ? project.subtitle_style?.color || "#FFD54F" : singerTimelineColor(cue, project);
}

export function singerLabel(cue: Cue, project: Pick<Project, "singers">) {
  return cue.singer_id
    ? project.singers?.[cue.singer_id]?.display_name || `${roleLabels[cue.role || "lead"]} ${cue.singer_id.split("-")[1]}`
    : roleLabels[cue.role || "lead"];
}

export function cueText(cue: Cue) {
  return cue.tokens.map((token) => token.text).join("");
}

export function lyricCharacters(text: string): string[] {
  const characters: string[] = [];
  let prefix = "";
  for (const char of Array.from(text)) {
    if (/[\s\p{P}]/u.test(char)) {
      if (characters.length) characters[characters.length - 1] += char;
      else prefix += char;
    } else {
      characters.push(prefix + char);
      prefix = "";
    }
  }
  return characters;
}

export function wordsFromTimingBlocks(text: string, start: number, end: number, blocks: Word[]): Word[] {
  const cue: Cue = { start, end, tokens: [{ text, ruby: "" }], reviewed: false, words: blocks };
  validateCues([cue], end);
  const words = blocks.flatMap(block => {
    const characters = lyricCharacters(block.text);
    if (!characters.length) throw new Error("每个色块需要包含歌词文字。");
    return characters.map((text, index) => ({ text,
      start: index === 0 ? block.start : Math.round((block.start + (block.end - block.start) * index / characters.length) * 1000) / 1000,
      end: index === characters.length - 1 ? block.end : Math.round((block.start + (block.end - block.start) * (index + 1) / characters.length) * 1000) / 1000,
    }));
  });
  validateCues([{ ...cue, words }], end);
  return words;
}

export function adjustTimingBlock(blocks: Word[], index: number, start: number, end: number,
  lineStart: number, lineEnd: number, edge?: "start" | "end"): Word[] {
  if (![start, end, lineStart, lineEnd].every(Number.isFinite) || !blocks[index] || !edge && end <= start) throw new Error("色块时间需要是有效秒数。");
  const selected = blocks[index], previous = blocks[index - 1], next = blocks[index + 1];
  const minimum = Math.max(.01, lyricCharacters(selected.text).length * .001);
  const lower = Math.max(lineStart, previous?.end ?? lineStart), upper = Math.min(lineEnd, next?.start ?? lineEnd);
  const clamp = (value: number, from: number, to: number) => Math.max(from, Math.min(Math.round(value * 1000) / 1000, to));
  if (upper - lower + 1e-9 < minimum) throw new Error("色块之间没有足够的时间。");
  if (edge === "start") { start = clamp(start, lower, selected.end - minimum); end = selected.end; }
  else if (edge === "end") { start = selected.start; end = clamp(end, selected.start + minimum, upper); }
  else {
    const duration = Math.max(minimum, Math.min(end - start, upper - lower));
    start = clamp(start, lower, upper - duration); end = Math.min(upper, start + duration);
  }
  return blocks.map((block, i) => i === index ? { ...block, start, end } : block);
}

export function lyricCoverage(cue: Cue, start: number, end: number) {
  const groups = cue.words?.length ? cue.words : [{ text: cueText(cue), start: cue.start, end: cue.end }];
  const parts: { text: string; covered: boolean }[] = [];
  for (const group of groups) {
    const characters = Array.from(group.text);
    characters.forEach((character, index) => {
      const from = group.start + (group.end - group.start) * index / characters.length;
      const to = group.start + (group.end - group.start) * (index + 1) / characters.length;
      const covered = from < end && to > start;
      const previous = parts[parts.length - 1];
      if (previous?.covered === covered) previous.text += character;
      else parts.push({ text: character, covered });
    });
  }
  return parts;
}

export function alignedReferenceCues(project?: Project): Cue[] {
  if (!project?.reference?.text.trim() || project.reference.status !== "lyrics_found") return [];
  return project.cues.filter((cue) => cue.alignment && !cue.alignment.estimated);
}
export function notation(cue: Cue) {
  return cue.tokens
    .map((token) => (token.ruby ? `{${token.text}|${token.ruby}}` : token.text))
    .join("");
}

export function reflowCues(project: Project, text: string): Project {
  const compact = (value: string) => value.replace(/\s/gu, "");
  const length = (value: string) => Array.from(compact(value)).length;
  let offset = 0;
  const ranges = project.cues.map(cue => {
    const start = offset;
    offset += length(cueText(cue));
    return { cue, start, end: offset };
  });
  const lines = text.split(/\r?\n/).map(line => line.trim()).filter(Boolean).map(parseNotation);
  const texts = lines.map(tokens => tokens.map(token => token.text).join(""));
  if (!lines.length || texts.map(compact).join("") !== project.cues.map(cue => compact(cueText(cue))).join(""))
    throw new Error("重新分句须保留原有歌词文字及顺序；可调整换行、空格和注音。改词请使用单行编辑。");
  const sliceGroups = (groups: Word[], start: number, end: number) => {
    let position = 0;
    return groups.flatMap(group => {
      const chars = Array.from(compact(group.text));
      const from = Math.max(0, start - position), to = Math.min(chars.length, end - position);
      position += chars.length;
      if (from >= to) return [];
      const time = (index: number) => index === 0 ? group.start : index === chars.length ? group.end
        : Math.round((group.start + (group.end - group.start) * index / chars.length) * 1000) / 1000;
      return [{ text: chars.slice(from, to).join(""), start: time(from), end: time(to) }];
    });
  };
  const restoreSpaces = (groups: Word[], text: string) => {
    const units = text.match(/\s*\S\s*/gu) || [];
    let position = 0;
    return groups.map(group => {
      const start = position;
      position += length(group.text);
      return { ...group, text: units.slice(start, position).join("") };
    });
  };
  offset = 0;
  let rangeIndex = 0;
  const cues = lines.map((tokens, index): Cue => {
    const start = offset;
    offset += length(texts[index]);
    while (rangeIndex < ranges.length && ranges[rangeIndex].end <= start) rangeIndex++;
    let rangeEnd = rangeIndex;
    while (rangeEnd < ranges.length && ranges[rangeEnd].start < offset) rangeEnd++;
    const parts = ranges.slice(rangeIndex, rangeEnd);
    const first = parts[0].cue;
    if (parts.some(({ cue }) => (cue.role || "lead") !== (first.role || "lead") || cue.singer_id !== first.singer_id))
      throw new Error("不同角色或演唱者的歌词须保留换行，分别配置句子。");
    if (parts.length === 1 && start === parts[0].start && offset === parts[0].end && JSON.stringify(tokens) === JSON.stringify(first.tokens))
      return first;
    const slices = parts.map(range => {
      const from = Math.max(0, start - range.start), to = Math.min(range.end, offset) - range.start;
      const words = sliceGroups(range.cue.words || [{ text: cueText(range.cue), start: range.cue.start, end: range.cue.end }], from, to);
      return { ...range, words,
        from: from === 0 ? range.cue.start : words[0].start,
        to: to === range.end - range.start ? range.cue.end : words.at(-1)!.end,
        blocks: range.cue.timing_blocks ? sliceGroups(range.cue.timing_blocks, from, to) : undefined };
    });
    const cue: Cue = { ...first, tokens, start: slices[0].from, end: slices.at(-1)!.to, reviewed: false };
    delete cue.alignment;
    delete cue.words;
    delete cue.timing_blocks;
    delete cue.word_timing_source;
    if (parts.every(part => part.cue.words?.length)) {
      cue.words = restoreSpaces(slices.flatMap(slice => slice.words), texts[index]);
      cue.word_timing_source = "manual";
    } else if (slices.some(slice => slice.cue.alignment?.estimated || !slice.cue.words?.length
      && (slice.from !== slice.cue.start || slice.to !== slice.cue.end))) {
      cue.alignment = { uncertain: true, estimated: true, probability: 0, word_detail: "unavailable" };
    }
    if (slices.every(slice => slice.blocks)) {
      cue.timing_blocks = restoreSpaces(slices.flatMap(slice => slice.blocks!), texts[index])
        .map(block => ({ ...block, start: Math.max(cue.start, block.start), end: Math.min(cue.end, block.end) }));
    }
    return cue;
  }).sort((a, b) => a.start - b.start);
  validateCues(cues, project.duration);
  for (const cue of cues) if (cue.timing_blocks) validateCues([{ ...cue, words: cue.timing_blocks }], project.duration);
  return { ...project, cues };
}

// Keep the established {漢字|かんじ} notation editable without interpreting markup.
export function parseNotation(text: string): Token[] {
  if (!text.trim() || text.length > 1500 || /[\x00-\x1f]/.test(text))
    throw new Error("请输入一行有效歌词。");
  const parts = text.split(/(\{[^{}|]+\|[^{}|]+\})/).filter(Boolean);
  const result = parts.map((part) => {
    const match = /^\{([^{}|]+)\|([^{}|]+)\}$/.exec(part);
    if (match) return { text: match[1], ruby: match[2] };
    if (/[{}]/.test(part))
      throw new Error("注音格式为 {漢字|かんじ}，普通花括号请使用全角字符。");
    return { text: part, ruby: "" };
  });
  if (result.reduce((length, token) => length + token.text.length, 0) > 500)
    throw new Error("每行歌词最多 500 字。");
  return result;
}

export function activeCue(cues: Cue[], time: number) {
  return cues.findIndex((cue) => cue.start <= time && time < cue.end);
}

// Male and female cues occupy separate lanes; group cues need both lanes.
export function rolesConflict(a: LyricRole = "lead", b: LyricRole = "lead") {
  return !((a === "male" && b === "female") || (a === "female" && b === "male"));
}

export function activeCues(cues: Cue[], time: number) {
  return cues.filter((cue) => cue.start <= time && time < cue.end)
    .sort((a, b) => Number(a.role === "female") - Number(b.role === "female"));
}

// Keep browser edits consistent with saved project timing constraints.
export function validateCues(cues: Cue[], duration: number) {
  const ends: Record<LyricRole, number> = { lead: 0, male: 0, female: 0, duet: 0 };
  let previous = 0;
  for (const cue of cues) {
    const role = cue.role || "lead";
    if (!Number.isFinite(cue.start) || !Number.isFinite(cue.end) || cue.start < previous ||
      cue.start < 0 || cue.end > duration + .05 || cue.start >= cue.end ||
      Object.entries(ends).some(([other, end]) => rolesConflict(role, other as LyricRole) && cue.start < end))
      throw new Error("歌词须按开始时间排列且在视频时长内；仅男声与女声可互相重叠。");
    previous = cue.start;
    ends[role] = cue.end;
    if (cue.words) {
      let boundary = cue.start;
      for (const word of cue.words) {
        if (!word.text.trim() || !Number.isFinite(word.start) || !Number.isFinite(word.end) ||
          word.start < boundary || word.end <= word.start || word.end > cue.end)
          throw new Error("逐词时间须依次排列、不重叠且位于本行范围内。");
        boundary = word.end;
      }
      if (!cue.words.length || cue.words.map(word => word.text).join("") !== cueText(cue))
        throw new Error("逐词文字必须与本行歌词完全一致。");
    }
  }
}

// A constant offset preserves acoustic intervals and silence gaps.
export function shiftCues(project: Project, indices: number[], seconds: number): Project {
  if (!Number.isFinite(seconds)) throw new Error("偏移量必须是有效秒数。");
  const selected = new Set(indices);
  const shifted = project.cues.map((cue, index) => {
    if (!selected.has(index)) return cue;
    const move = (time: number) => Math.round((time + seconds) * 1000) / 1000;
    const result: Cue = { ...cue, start: move(cue.start), end: move(cue.end), reviewed: false };
    if (cue.words) result.words = cue.words.map(word => ({ ...word, start: move(word.start), end: move(word.end) }));
    if (cue.timing_blocks) result.timing_blocks = cue.timing_blocks.map(block => ({ ...block, start: move(block.start), end: move(block.end) }));
    delete result.alignment;
    return result;
  }).sort((a, b) => a.start - b.start);
  validateCues(shifted, project.duration);
  return { ...project, cues: shifted };
}

export function timingWarning(cue: Cue) {
  const alignment = cue.alignment as { uncertain?: boolean; estimated?: boolean; word_detail?: string } | undefined;
  return alignment?.estimated ? "时间待打点" : alignment?.uncertain ? "对齐待试听"
    : alignment?.word_detail === "unavailable" ? "逐字待校" : !cue.words?.length ? "行级时间" : "";
}

// Expose one acoustic review state to the lyric list and overview.
export function alignmentHighlight(cue: Cue): "unmatched" | "uncertain" | "" {
  const alignment = cue.alignment as { estimated?: boolean; uncertain?: boolean } | undefined;
  return alignment?.estimated ? "unmatched" : alignment?.uncertain ? "uncertain" : "";
}

// Reorder a changed singer cue without changing other rows or losing selection.
export function replaceCue(project: Project, index: number, updated: Cue) {
  const cues = project.cues.map((cue, i) => i === index ? updated : cue).sort((a, b) => a.start - b.start);
  validateCues(cues, project.duration);
  return { value: { ...project, cues }, index: cues.indexOf(updated) };
}

export function progress(start: number, end: number, time: number) {
  return end <= start
    ? 0
    : Math.max(0, Math.min(1, (time - start) / (end - start)));
}

// Split timed groups at ruby boundaries without changing their real word interval.
export function timedTokens(cue: Cue, time: number) {
  let tokenOffset = 0;
  return cue.tokens.map((token) => {
    const tokenStart = tokenOffset;
    tokenOffset += token.text.length;
    let wordOffset = 0;
    const pieces = (cue.words || []).flatMap((word) => {
      const wordStart = wordOffset;
      wordOffset += word.text.length;
      const start = Math.max(tokenStart, wordStart);
      const end = Math.min(tokenOffset, wordOffset);
      if (start >= end) return [];
      const filled = progress(word.start, word.end, time) * word.text.length;
      return [
        {
          text: word.text.slice(start - wordStart, end - wordStart),
          fill: Math.max(
            0,
            Math.min(1, (filled - (start - wordStart)) / (end - start)),
          ),
        },
      ];
    });
    return { ...token, pieces };
  });
}

export function formatTime(seconds: number) {
  if (!Number.isFinite(seconds)) return "0:00";
  return `${Math.floor(seconds / 60)}:${String(Math.floor(seconds % 60)).padStart(2, "0")}`;
}

// Editing text or its enclosing interval invalidates model-derived word timestamps.
export function editCue(
  cue: Cue,
  text: string,
  start: number,
  end: number,
): Cue {
  const tokens = parseNotation(text);
  const changed =
    tokens.map((token) => token.text).join("") !== cueText(cue) ||
    start !== cue.start ||
    end !== cue.end;
  const result: Cue = { ...cue, tokens, start, end, reviewed: false };
  if (changed) {
    delete result.words;
    delete result.timing_blocks;
    delete result.word_timing_source;
    delete result.alignment;
  }
  return result;
}

// LRC provides line timestamps; word tracking stays unavailable until alignment.
export function parseLrc(text: string, duration: number): Cue[] {
  let offset = 0;
  const offsetMatch = text.match(/\[offset:([+-]?\d+)\]/i);
  if (offsetMatch) offset = Number(offsetMatch[1]) / 1000;
  const rows: { start: number; text: string }[] = [];
  for (const line of text.split(/\r?\n/)) {
    const matches = [...line.matchAll(/\[(\d+):(\d{1,2}(?:\.\d{1,3})?)\]/g)];
    const content = line.replace(/\[[^\]]+\]/g, "").trim();
    if (!content) continue;
    for (const match of matches)
      rows.push({
        start: Math.max(0, Number(match[1]) * 60 + Number(match[2]) + offset),
        text: content,
      });
  }
  rows.sort((a, b) => a.start - b.start);
  if (!rows.length)
    throw new Error("没有找到 LRC 时间标签，例如 [00:12.50]歌词。");
  if (
    rows.some(
      (row, i) =>
        row.start >= duration || (i > 0 && row.start === rows[i - 1].start),
    )
  )
    throw new Error("LRC 包含重复或超出视频时长的时间，请先修正。");
  return rows.map((row, i) => ({
    start: row.start,
    end: rows[i + 1]?.start ?? duration,
    tokens: parseNotation(row.text),
    reviewed: false,
  }));
}

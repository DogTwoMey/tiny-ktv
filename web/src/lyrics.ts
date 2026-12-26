import type { Cue, LyricRole, Project, Token, Word } from "./types";

export const roleLabels: Record<LyricRole, string> = { lead: "主唱", male: "男声", female: "女声", duet: "合唱" };
export const roleColors: Record<LyricRole, string> = { lead: "", male: "#78C8FF", female: "#FF91C3", duet: "#C9A1FF" };
export const HARMONY_TIMELINE_COLOR = "#B39DDB";
export const HARMONY_HIGHLIGHT_COLOR = "#DFD2FF";

// Keep one singer's timeline color stable across edits and reloads.
export function singerTimelineColor(cue: Cue, project?: Pick<Project, "singers" | "role_colors">) {
  if (isHarmonyCue(cue) && cue.role_source !== "manual") return HARMONY_TIMELINE_COLOR;
  const role = cue.role || "lead";
  const configured = (cue.singer_id ? project?.singers?.[cue.singer_id]?.color : undefined) || project?.role_colors?.[role];
  if (configured) return configured;
  const palette = cue.role === "male" ? ["#78C8FF", "#69D5C5", "#9CAEFF", "#6CB7E6", "#5EEAD4", "#818CF8", "#38BDF8", "#A5B4FC"]
    : cue.role === "female" ? ["#FF91C3", "#F4AD83", "#DCA5F0", "#F1BE77", "#FB7185", "#C084FC", "#FDBA74", "#F472B6"] : null;
  if (!palette) return cue.role === "duet" ? "#C9A1FF" : "#B8CCD4";
  const number = Number(cue.singer_id?.split("-")[1] || 1);
  return palette[(number - 1) % palette.length];
}

export function lyricHighlightColor(cue: Cue, project: Pick<Project, "singers" | "role_colors" | "subtitle_style">) {
  if (isHarmonyCue(cue) && cue.role_source !== "manual") return HARMONY_HIGHLIGHT_COLOR;
  return (cue.role || "lead") === "lead" && !project.role_colors?.lead
    ? project.subtitle_style?.color || "#FFD54F" : singerTimelineColor(cue, project);
}

const voiceCache = new WeakMap<Cue[], { ids: string[]; solo: boolean }>();

export function singingVoices(cues: Cue[]) {
  const cached = voiceCache.get(cues);
  if (cached) return cached;
  const voices = cues.filter(cue => (cue.role === "male" || cue.role === "female") &&
    (cue.role_source === "manual" || !isHarmonyCue(cue)));
  const ids = [...new Set(voices.flatMap(cue => cue.singer_id ? [cue.singer_id] : []))];
  const result = { ids, solo: ids.length <= 1 && new Set(voices.map(cue => cue.role)).size <= 1 };
  voiceCache.set(cues, result);
  return result;
}

export function singerName(id: string, singers: Project["singers"], ids = Object.keys(singers ?? {})) {
  const [role, number] = id.split("-");
  const label = roleLabels[role as LyricRole];
  const name = singers?.[id]?.display_name;
  if (name && name.trim() !== label && name.replace(/\s+/g, "") !== label + number) return name;
  return ids.some(other => other !== id && other.startsWith(`${role}-`)) ? `${label} ${number}` : label;
}

export function singerLabel(cue: Cue, project: Partial<Pick<Project, "singers" | "cues">>) {
  if (isHarmonyCue(cue) && cue.role_source !== "manual") return "和声";
  if (!cue.singer_id) return roleLabels[cue.role || "lead"];
  return singerName(cue.singer_id, project.singers, project.cues && singingVoices(project.cues).ids);
}

export function cueText(cue: Cue) {
  return cue.tokens.map((token) => token.text).join("");
}

const HARMONY_PREFIX_RE =
  /^[\[\【\(（\s]*(?:和声|合音|伴唱|背景音?|垫音|回声|backing(?:\s+vocals?)?|harmony|ad-?lib)\s*[:：\]\】\)）]\s*/i;
const PAREN_GROUP_RE = /\([^()]*\)|（[^（）]*）/g;

export function isHarmonyCue(cue: Cue): boolean {
  const stripped = cueText(cue).trim();
  if (!stripped) return false;
  if (HARMONY_PREFIX_RE.test(stripped)) return true;
  if ("(（".includes(stripped[0]) && ")）".includes(stripped[stripped.length - 1])) {
    return !/[\p{L}\p{N}]/u.test(stripped.replace(PAREN_GROUP_RE, ""));
  }
  return false;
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
  return project.cues.filter((cue) => (cue.alignment && !cue.alignment.estimated) || (cue.reviewed && !cue.alignment));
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
  }).sort((a, b) => a.start - b.start || Number(isHarmonyCue(a)) - Number(isHarmonyCue(b)));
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

// Harmony cues occupy a dedicated centered lane independent of regular KTV singer lanes.
export function cuesConflict(a: Cue, b: Cue) {
  const aHarmony = isHarmonyCue(a);
  const bHarmony = isHarmonyCue(b);
  if (aHarmony || bHarmony) return aHarmony && bHarmony;
  return rolesConflict(a.role || "lead", b.role || "lead");
}

export function activeCues(cues: Cue[], time: number) {
  return cues.filter((cue) => cue.start <= time && time < cue.end)
    .sort((a, b) => Number(isHarmonyCue(b)) - Number(isHarmonyCue(a)) || Number(a.role === "female") - Number(b.role === "female"));
}

// Keep browser edits consistent with saved project timing constraints.
export function validateCues(cues: Cue[], duration: number) {
  const ends: Record<LyricRole, number> = { lead: 0, male: 0, female: 0, duet: 0 };
  let harmonyEnd = 0;
  let previous = 0;
  for (const cue of cues) {
    const role = cue.role || "lead";
    const harmony = isHarmonyCue(cue);
    if (!Number.isFinite(cue.start) || !Number.isFinite(cue.end) || cue.start < previous ||
      cue.start < 0 || cue.end > duration + .05 || cue.start >= cue.end) {
      throw new Error("歌词须按开始时间排列且在视频时长内；仅男声与女声可互相重叠。");
    }
    if (harmony) {
      if (cue.start < harmonyEnd) {
        throw new Error("歌词须按开始时间排列且在视频时长内；和声歌词之间不可互相重叠。");
      }
      previous = cue.start;
      harmonyEnd = cue.end;
    } else {
      if (Object.entries(ends).some(([other, end]) => rolesConflict(role, other as LyricRole) && cue.start < end)) {
        throw new Error("歌词须按开始时间排列且在视频时长内；仅男声与女声可互相重叠。");
      }
      previous = cue.start;
      ends[role] = cue.end;
    }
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
  }).sort((a, b) => a.start - b.start || Number(isHarmonyCue(a)) - Number(isHarmonyCue(b)));
  validateCues(shifted, project.duration);
  return { ...project, cues: shifted };
}

export function timingWarning(cue: Cue) {
  const alignment = cue.alignment;
  if (isHarmonyCue(cue)) return alignment?.estimated ? "和声时间待确认" : alignment?.uncertain ? "和声待试听" : "";
  return alignment?.estimated ? "时间待打点" : alignment?.uncertain ? "对齐待试听"
    : alignment?.word_detail === "unavailable" ? "逐字待校" : !cue.words?.length ? "行级时间" : "";
}

// Expose one acoustic review state to the lyric list and overview.
export function alignmentHighlight(cue: Cue): "unmatched" | "uncertain" | "" {
  const alignment = cue.alignment;
  if (isHarmonyCue(cue)) return "";
  return alignment?.estimated ? "unmatched" : alignment?.uncertain ? "uncertain" : "";
}

export function needsTimingReview(cue: Cue) {
  return !isHarmonyCue(cue) && Boolean(
    cue.alignment?.estimated || cue.alignment?.uncertain || cue.alignment?.word_detail === "unavailable",
  );
}

// Check whether a cue still requires human confirmation or has an unresolved alignment warning.
export function cueNeedsReview(cue: Cue): boolean {
  return !cue.reviewed || Boolean(cue.alignment?.estimated) || needsTimingReview(cue);
}

// Confirm a cue's timing as human-verified and clear provisional/uncertain alignment warnings.
export function confirmCue(cue: Cue): Cue {
  const next: Cue = { ...cue, reviewed: true };
  if (next.alignment) {
    if (next.alignment.estimated) {
      delete next.alignment;
    } else {
      next.alignment = {
        uncertain: false,
        probability: typeof next.alignment.probability === "number" ? next.alignment.probability : 1,
      };
    }
  }
  return next;
}

export function sameTimingLine(current: Cue, target: Cue) {
  return current.start === target.start && current.end === target.end &&
    (current.role || "lead") === (target.role || "lead") && current.singer_id === target.singer_id &&
    cueText(current) === cueText(target);
}

export function sameTimingTarget(current: Cue | undefined, target: Cue) {
  return current && sameTimingLine(current, target) && notation(current) === notation(target);
}

export function canFillWordTiming(cue: Cue) {
  return cue.reviewed && !cue.alignment?.estimated && !cue.alignment?.uncertain &&
    !cue.words?.length && !cue.timing_blocks?.length && cue.word_timing_source !== "manual";
}

// Trim a neighbor cue when an adjacent boundary moves while preserving still-valid word timing.
function trimNeighborCue(cue: Cue, start: number, end: number): Cue {
  const next: Cue = { ...cue, start, end };
  if (cue.words?.length && (cue.words[0].start < start || cue.words.at(-1)!.end > end)) {
    delete next.words;
    delete next.timing_blocks;
    delete next.word_timing_source;
    delete next.alignment;
  } else if (cue.timing_blocks?.length && (cue.timing_blocks[0].start < start || cue.timing_blocks.at(-1)!.end > end)) {
    delete next.timing_blocks;
  }
  return next;
}

// Adjust or mark one cue's interval/shift while trimming touching same-lane neighbors.
export function retuneCue(
  project: Project,
  index: number,
  change: { start?: number; end?: number; shift?: number; reviewed?: boolean },
): { value: Project; index: number } {
  const current = project.cues[index];
  if (!current) throw new Error("未找到要调整的歌词行。");
  const round = (v: number) => Math.round(v * 100) / 100;
  const maxTime = Math.max(0.1, round(project.duration));
  const cues = project.cues.map((item) => ({ ...item }));

  let nextStart: number;
  let nextEnd: number;
  let updated: Cue;

  if (change.shift !== undefined) {
    if (!Number.isFinite(change.shift)) throw new Error("偏移量必须是有效秒数。");
    const span = Math.max(0.05, round(current.end - current.start));
    nextStart = Math.max(0, Math.min(round(current.start + change.shift), Math.max(0, round(maxTime - span))));
    const actualDelta = round(nextStart - current.start);
    nextEnd = Math.min(maxTime, Math.max(round(nextStart + 0.05), round(current.end + actualDelta)));
    const moveWord = (w: Word) => ({
      ...w,
      start: Math.max(nextStart, Math.min(nextEnd, Math.round((w.start + actualDelta) * 1000) / 1000)),
      end: Math.max(nextStart, Math.min(nextEnd, Math.round((w.end + actualDelta) * 1000) / 1000)),
    });
    updated = {
      ...current,
      start: nextStart,
      end: nextEnd,
      reviewed: change.reviewed ?? true,
    };
    if (current.words?.length) {
      const shiftedWords = current.words.map(moveWord);
      if (shiftedWords.every((w, i) => w.end > w.start && (i === 0 || w.start >= shiftedWords[i - 1].end))) {
        updated.words = shiftedWords;
      } else {
        delete updated.words;
        delete updated.timing_blocks;
        delete updated.word_timing_source;
      }
    }
    if (current.timing_blocks?.length && updated.words) {
      updated.timing_blocks = current.timing_blocks.map(moveWord);
    }
    delete updated.alignment;
  } else {
    const rawStart = change.start ?? current.start;
    const rawEnd = change.end ?? current.end;
    if (!Number.isFinite(rawStart) || !Number.isFinite(rawEnd)) throw new Error("时间必须是有效秒数。");
    nextStart = Math.max(0, Math.min(round(rawStart), round(maxTime - 0.05)));
    if (change.start !== undefined && change.end === undefined && rawEnd <= nextStart + 0.05) {
      const nextConflict = cues.find((item, i) => i > index && cuesConflict(current, item) && item.start > nextStart + 0.1);
      const fallbackEnd = Math.max(nextStart + 2.5, current.end);
      nextEnd = Math.min(maxTime, nextConflict ? Math.min(nextConflict.start, fallbackEnd) : fallbackEnd);
      nextEnd = Math.max(round(nextStart + 0.05), round(nextEnd));
    } else if (change.end !== undefined && change.start === undefined && rawEnd <= nextStart + 0.05) {
      throw new Error("结束时间需要晚于本句起唱时间。");
    } else {
      nextEnd = Math.min(maxTime, Math.max(round(nextStart + 0.05), round(rawEnd)));
    }
    updated = {
      ...editCue(current, notation(current), nextStart, nextEnd),
      reviewed: change.reviewed ?? true,
    };
  }

  for (let i = 0; i < index; i++) {
    const prev = cues[i];
    if (cuesConflict(updated, prev) && prev.end > nextStart && prev.start + 0.05 <= nextStart) {
      cues[i] = trimNeighborCue(prev, prev.start, nextStart);
    }
  }
  for (let i = index + 1; i < cues.length; i++) {
    const after = cues[i];
    if (cuesConflict(updated, after) && after.start < nextEnd && after.end - 0.05 >= nextEnd) {
      cues[i] = trimNeighborCue(after, nextEnd, after.end);
    }
  }

  cues[index] = updated;
  cues.sort((a, b) => a.start - b.start || Number(isHarmonyCue(a)) - Number(isHarmonyCue(b)));
  validateCues(cues, project.duration);
  return { value: { ...project, cues }, index: cues.indexOf(updated) };
}

// Reorder a changed singer cue without changing other rows or losing selection.
export function replaceCue(project: Project, index: number, updated: Cue) {
  const cues = project.cues.map((cue, i) => i === index ? updated : cue)
    .sort((a, b) => a.start - b.start || Number(isHarmonyCue(a)) - Number(isHarmonyCue(b)));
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
  const intervals = cue.words?.length ? cue.words : cue.timing_blocks;
  if (!intervals?.length) {
    const runs = cue.tokens.map(token => lyricCharacters(token.text));
    const length = runs.reduce((total, run) => total + run.length, 0);
    let remaining = progress(cue.start, cue.end, time) * length;
    return cue.tokens.map((token, index) => {
      const pieces = runs[index].map((text, i) => ({ text, fill: progress(i, i + 1, remaining) }));
      if (!pieces.length) pieces.push({ text: token.text, fill: remaining > 0 ? 1 : 0 });
      remaining -= runs[index].length;
      return { ...token, pieces };
    });
  }

  let tokenOffset = 0;
  return cue.tokens.map((token) => {
    const tokenStart = tokenOffset;
    tokenOffset += token.text.length;
    let wordOffset = 0;
    const pieces = intervals.flatMap((word) => {
      const wordStart = wordOffset;
      wordOffset += word.text.length;
      const start = Math.max(tokenStart, wordStart);
      const end = Math.min(tokenOffset, wordOffset);
      if (start >= end) return [];
      const first = wordOffset - word.text.trimStart().length;
      const last = wordStart + word.text.trimEnd().length;
      const cursor = first + progress(word.start, word.end, time) * (last - first);
      return [{
        text: word.text.slice(start - wordStart, end - wordStart),
        fill: progress(Math.max(first, start), Math.min(last, end), cursor),
      }];
    });
    return { ...token, pieces };
  });
}

export function formatTime(seconds: number) {
  if (!Number.isFinite(seconds)) return "0:00";
  return `${Math.floor(seconds / 60)}:${String(Math.floor(seconds % 60)).padStart(2, "0")}`;
}

// Show tenths of a second when start and end fall inside the same whole second.
export function formatCueRange(start: number, end: number) {
  if (!Number.isFinite(start) || !Number.isFinite(end)) return "0:00 — 0:00";
  if (Math.floor(start) === Math.floor(end) || end - start < 1) {
    const precise = (value: number) => {
      const totalTenths = Math.round(Math.max(0, value) * 10);
      const mins = Math.floor(totalTenths / 600);
      const secs = Math.floor((totalTenths % 600) / 10);
      const tenths = totalTenths % 10;
      return `${mins}:${String(secs).padStart(2, "0")}.${tenths}`;
    };
    return `${precise(start)} — ${precise(end)}`;
  }
  return `${formatTime(start)} — ${formatTime(end)}`;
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

const LRC_WORD_TAG = /<(\d{1,5}):(\d{1,2}(?:\.\d{1,3})?)>/g;

function lrcTime(tag: RegExpMatchArray, offset = 0) {
  const seconds = Number(tag[2]);
  if (seconds >= 60) throw new Error("LRC 秒数必须小于 60。");
  return Math.round((Number(tag[1]) * 60 + seconds + offset) * 1000) / 1000;
}

function lrcCue(start: number, end: number, lyric: string, shift: number): Cue {
  const plain = lyric.replace(LRC_WORD_TAG, "").trim();
  if (/<\d+:/.test(plain)) throw new Error("LRC 逐字时间格式应为 <分:秒.毫秒>。");
  const cue: Cue = { start, end, tokens: parseNotation(plain), reviewed: false };
  const tags = [...lyric.matchAll(LRC_WORD_TAG)];
  if (!tags.length) return cue;
  const words: Word[] = [];
  let cursor = 0;
  for (const tag of [...tags, null]) {
    const boundary = tag ? lrcTime(tag, shift) : end;
    if (boundary < start || boundary > end) throw new Error("LRC 逐字时间必须依次排列且位于本句范围内。");
    const part = lyric.slice(cursor, tag?.index);
    if (part.trim()) {
      const text = parseNotation(part).map(token => token.text).join("");
      words.push({ text, start, end: boundary });
    } else if (words.length) {
      words.at(-1)!.text += part;
    }
    if (tag) {
      start = boundary;
      cursor = tag.index + tag[0].length;
    }
  }
  words[0].text = words[0].text.trimStart();
  const last = words.at(-1)!;
  last.text = last.text.trimEnd();
  return { ...cue, end: last.end, words, word_timing_source: "synced_lrc" };
}

export function parseLrc(text: string, duration: number): Cue[] {
  if (text.length > 100000) throw new Error("LRC 最多 100000 字。");
  const offset = Number(text.match(/\[offset:([+-]?\d{1,9})\]/i)?.[1] ?? 0) / 1000;
  const rows: { start: number; text: string; shift: number }[] = [];
  const breaks = new Set<number>();
  let total = 0, expanded = 0;
  for (const line of text.replace(/^\uFEFF/, "").split(/\r\n?|\n/)) {
    const matches = [...line.matchAll(/\[(\d{1,5}):(\d{1,2}(?:\.\d{1,3})?)\]/g)];
    if (!matches.length) continue;
    const content = line.replace(/\[[^\[\]]*\]/g, "").trim();
    const plain = content.replace(LRC_WORD_TAG, "").trim();
    if (!plain) {
      if (line.trim() === matches[0][0]) {
        const stop = lrcTime(matches[0], offset);
        if (stop > 0 && stop < duration) breaks.add(stop);
      }
      continue;
    }
    total += matches.length * (Array.from(plain).length + 1);
    expanded += matches.length * content.length;
    if (expanded > 100000) throw new Error("LRC 展开后含时间标签最多 100000 字。");
    if (total - 1 > 10000) throw new Error("LRC 展开后歌词最多 10000 字。");
    const base = lrcTime(matches[0]);
    for (const match of matches) {
      const start = lrcTime(match, offset);
      rows.push({ start, text: content, shift: Math.round((start - base) * 1000) / 1000 });
    }
  }
  if (!rows.length)
    throw new Error("没有找到 LRC 时间标签，例如 [00:12.50]歌词。");
  if (breaks.size) {
    for (const row of rows) breaks.delete(row.start);
    for (const start of breaks) rows.push({ start, text: "", shift: 0 });
  }
  rows.sort((a, b) => a.start - b.start);
  if (rows.some((row, i) => row.start < 0 || row.start >= duration || (i > 0 && row.start === rows[i - 1].start)))
    throw new Error("LRC 包含重复或超出视频时长的时间，请先修正。");
  const cues = rows.flatMap((row, i) => row.text ? [lrcCue(row.start, rows[i + 1]?.start ?? duration, row.text, row.shift)] : []);
  validateCues(cues, duration);
  return cues;
}

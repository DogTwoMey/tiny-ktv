import { isHarmonyCue, roleLabels, singerName, singingVoices, validateCues } from "../../lyrics";
import type { Cue, LyricRole, Project } from "../../types";

export interface LyricTimelineRow {
  id: string;
  role: LyricRole;
  label: string;
  cueIndices: number[];
  childCount: number;
  child: boolean;
}

// Keep each gender's complete overview above its optional singer breakdown.
export function lyricTimelineRows(project: Pick<Project, "cues" | "singers">, expanded: readonly string[]): LyricTimelineRow[] {
  const rows: LyricTimelineRow[] = [];
  for (const role of ["male", "female", "duet", "lead"] as const) {
    const cueIndices = project.cues.flatMap((cue, index) =>
      !(isHarmonyCue(cue) && cue.role_source !== "manual") && (cue.role || "lead") === role ? [index] : [],
    );
    if (!cueIndices.length) continue;
    const singerIds =
      role === "male" || role === "female"
        ? [...new Set(cueIndices.map((index) => project.cues[index].singer_id).filter((id): id is string => !!id))]
        : [];
    const unassigned = singerIds.length ? cueIndices.filter((index) => !project.cues[index].singer_id) : [];
    const hasChildren = singerIds.length > 1 || (unassigned.length > 0 && cueIndices.some(index => {
      const cue = project.cues[index];
      return cue.singer_id && cue.role_source === "manual";
    }));
    rows.push({
      id: role,
      role,
      label: roleLabels[role],
      cueIndices,
      childCount: hasChildren ? singerIds.length + Number(unassigned.length > 0) : 0,
      child: false,
    });
    if (!hasChildren || !expanded.includes(role)) continue;
    for (const id of singerIds) {
      rows.push({
        id,
        role,
        label: singerName(id, project.singers, singerIds),
        cueIndices: cueIndices.filter((index) => project.cues[index].singer_id === id),
        childCount: 0,
        child: true,
      });
    }
    if (unassigned.length) {
      rows.push({ id: `${role}-unassigned`, role, label: "未区分", cueIndices: unassigned, childCount: 0, child: true });
    }
  }
  const harmonyIndices = project.cues.flatMap((cue, index) =>
    isHarmonyCue(cue) && cue.role_source !== "manual" ? [index] : [],
  );
  if (harmonyIndices.length) {
    rows.push({ id: "harmony", role: "lead", label: "和声", cueIndices: harmonyIndices, childCount: 0, child: false });
  }
  return rows;
}

const MAX_SINGERS = 40;

function singerIds(project: Project) {
  return [...Object.keys(project.singers ?? {}), ...singingVoices(project.cues).ids];
}

export function nextSinger(project: Project, role?: LyricRole) {
  if (role !== "male" && role !== "female") return;
  if (Object.keys(project.singers ?? {}).length >= MAX_SINGERS) return;
  const mix = project.mix_settings;
  const ids = singerIds(project);
  const used = new Set([...ids, ...Object.keys(mix?.singer_gains ?? {}), ...(mix?.singer_solo ?? [])]);
  for (const cue of project.cues) if (cue.singer_id) used.add(cue.singer_id);
  const names = new Set(Object.values(project.singers ?? {}).map(singer => singer.display_name.trim()));
  for (let number = 1; number <= 99; number++) {
    const id = `${role}-${number}`;
    if (used.has(id)) continue;
    const name = singerName(id, project.singers, ids);
    if (!names.has(name)) return { id, name };
  }
}

function refreshSingerNames(project: Project) {
  const singers = project.singers;
  if (!singers) return;
  const ids = singerIds(project);
  for (const [id, singer] of Object.entries(singers)) {
    const name = singerName(id, singers, ids);
    if (singer.display_name !== name) singers[id] = { ...singer, display_name: name };
  }
}

export function assignCueRole(
  project: Project,
  indices: ReadonlySet<number>,
  role: LyricRole,
  singerId?: string,
  newName?: string,
): Project {
  if (singerId && !singerId.startsWith(`${role}-`)) throw new Error("演唱者与声部不匹配。");
  const cues = project.cues.map((cue, index): Cue => {
    if (!indices.has(index)) return cue;
    const updated: Cue = { ...cue, role, role_source: "manual" };
    delete updated.role_score;
    delete updated.singer_score;
    if (singerId) updated.singer_id = singerId;
    else delete updated.singer_id;
    if ((cue.role || "lead") !== role) updated.reviewed = false;
    return updated;
  });
  validateCues(cues, project.duration);
  const next = { ...project, cues };
  if (singerId && !project.singers?.[singerId]) {
    const singers = Object.values(project.singers ?? {});
    const name = newName?.trim() || singerName(singerId, project.singers, singerIds(project));
    if (singers.length >= MAX_SINGERS) throw new Error("每首歌最多可设置 40 个角色。");
    if (name.length > 40 || /[\x00-\x1f]/.test(name)) throw new Error("角色名称最多 40 字，不能含控制字符。");
    if (singers.some(singer => singer.display_name.trim() === name)) throw new Error("已有同名角色，请换个名称。");
    next.singers = { ...project.singers, [singerId]: { display_name: name } };
    refreshSingerNames(next);
  }
  return next;
}

export function singleSingerProject(project: Project): Project {
  const cues = project.cues.map(({ role, role_source, role_score, singer_id, singer_score, overlap_state, ...cue }) => cue);
  let lastEnd = 0;
  for (const [index, cue] of cues.entries()) {
    if (isHarmonyCue(cue)) continue;
    if (cue.start < lastEnd) throw new Error(`第 ${index + 1} 句和前一句主唱时间重叠，请先调整时间轴再切换为单人演唱。`);
    lastEnd = cue.end;
  }
  const next: Project = { ...project, cues, singer_mode: "off", singers: {} };
  delete next.singer_analysis;
  delete next.singer_identity;
  if (project.mix_settings) next.mix_settings = { ...project.mix_settings, singer_gains: {}, singer_solo: [] };
  return next;
}

export function mergeSinger(project: Project, source: string, target: string): Project {
  const role = project.cues.find(cue => cue.singer_id === target)?.role;
  const indices = new Set(project.cues.flatMap((cue, i) => cue.singer_id === source ? [i] : []));
  if (!indices.size || source === target || !role) throw new Error("请选择两个不同的在用角色。");
  const next = assignCueRole(project, indices, role, target);
  next.singers = { ...next.singers };
  delete next.singers[source];
  if (project.singer_analysis?.stem_by_singer?.[source]) {
    const routes = { ...project.singer_analysis.stem_by_singer };
    delete routes[source];
    next.singer_analysis = { ...project.singer_analysis, stem_by_singer: routes };
  }
  refreshSingerNames(next);
  const mix = project.mix_settings;
  if (mix) {
    next.mix_settings = { ...mix };
    if (mix.singer_gains) {
      next.mix_settings.singer_gains = { ...mix.singer_gains };
      delete next.mix_settings.singer_gains[source];
    }
    if (mix.singer_solo) next.mix_settings.singer_solo = mix.singer_solo.filter(id => id !== source);
  }
  return next;
}

export const RULER_HEIGHT = 34;
export const LANE_HEIGHT = 42;

export interface TimelinePoint {
  x: number;
  y: number;
}

export function cuesInBox(
  rows: LyricTimelineRow[], cues: Cue[], secondsPerPixel: number, a: TimelinePoint, b: TimelinePoint,
) {
  const start = Math.min(a.x, b.x) * secondsPerPixel;
  const end = Math.max(a.x, b.x) * secondsPerPixel;
  const top = Math.min(a.y, b.y);
  const bottom = Math.max(a.y, b.y);
  const indices = new Set<number>();
  rows.forEach((row, i) => {
    const laneTop = RULER_HEIGHT + i * LANE_HEIGHT;
    if (bottom < laneTop || top >= laneTop + LANE_HEIGHT) return;
    for (const index of row.cueIndices) {
      if (cues[index].end > start && cues[index].start < end) indices.add(index);
    }
  });
  return indices;
}

// Choose readable time marks for the visible span of a lyric timeline.
export function timelineTickStep(duration: number, zoom: number): number {
  const target = duration / (Math.max(1, zoom) * 8);
  return (
    [1, 2, 5, 10, 15, 30, 60, 120, 300, 600, 900, 1800, 3600].find((step) => step >= target) ??
    Math.ceil(target / 3600) * 3600
  );
}

// Keep the requested time near the middle of a horizontally scrolled timeline.
export function timelineScrollLeft(duration: number, time: number, viewport: number, content: number): number {
  if (duration <= 0 || viewport <= 0 || content <= viewport) return 0;
  return Math.max(0, Math.min(content - viewport, (time / duration) * content - viewport / 2));
}

// Follow playback only after the cursor crosses the viewport's middle margins.
export function timelineFollowScrollLeft(
  duration: number,
  time: number,
  viewport: number,
  content: number,
  left: number,
): number {
  if (duration <= 0 || viewport <= 0 || content <= viewport) return 0;
  const cursor = Math.max(0, Math.min(content, (time / duration) * content));
  const target =
    cursor < left + viewport * 0.25
      ? cursor - viewport * 0.25
      : cursor > left + viewport * 0.75
        ? cursor - viewport * 0.75
        : left;
  return Math.max(0, Math.min(content - viewport, target));
}

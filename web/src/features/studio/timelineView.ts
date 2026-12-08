import { isHarmonyCue, roleLabels } from "../../lyrics";
import type { LyricRole, Project } from "../../types";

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
    rows.push({
      id: role,
      role,
      label: roleLabels[role],
      cueIndices,
      childCount: singerIds.length + Number(unassigned.length > 0),
      child: false,
    });
    if (!expanded.includes(role)) continue;
    for (const id of singerIds) {
      rows.push({
        id,
        role,
        label: project.singers?.[id]?.display_name || `${roleLabels[role]} ${id.split("-")[1]}`,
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

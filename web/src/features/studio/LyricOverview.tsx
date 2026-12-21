import { useEffect, useMemo, useRef, useState, type CSSProperties, type MouseEvent, type PointerEvent } from "react";
import {
  Alert, Button, Dialog, DialogActions, DialogContent, DialogTitle, Divider, IconButton, ListSubheader, Menu, MenuItem,
  Stack, TextField, Tooltip, Typography,
} from "@mui/material";
import { AddRounded, CloseRounded, MergeRounded, MyLocationRounded, ZoomInRounded, ZoomOutRounded } from "@mui/icons-material";
import {
  HARMONY_TIMELINE_COLOR, alignmentHighlight, cueText, formatTime, roleColors, roleLabels, singerLabel, singerTimelineColor,
} from "../../lyrics";
import type { Cue, LyricRole, Project } from "../../types";
import {
  LANE_HEIGHT, RULER_HEIGHT, assignCueRole, cuesInBox, lyricTimelineRows, mergeSinger, nextSinger,
  timelineFollowScrollLeft, timelineScrollLeft, timelineTickStep, type TimelinePoint,
} from "./timelineView";

interface Props {
  project: Project;
  time: number;
  seek?: { time: number; key: number };
  selected: number;
  currentPlayingCues: Cue[];
  timelineZoom: number;
  setTimelineZoom: (zoom: number) => void;
  disabled: boolean;
  onSelect: (index: number) => void;
  onCommit: (next: Project) => void;
}

interface RoleMenu {
  left: number;
  top: number;
  mergeFrom?: string;
}

function pointerPosition(event: PointerEvent<HTMLDivElement>) {
  const bounds = event.currentTarget.getBoundingClientRect();
  return { x: event.clientX - bounds.left, y: event.clientY - bounds.top };
}

export default function LyricOverview({
  project, time, seek, selected, currentPlayingCues, timelineZoom, setTimelineZoom, disabled, onSelect, onCommit,
}: Props) {
  const timelineScroll = useRef<HTMLDivElement>(null);
  const timelineFollowPausedUntil = useRef(0);
  const [expandedTimelineRoles, setExpandedTimelineRoles] = useState<string[]>([]);
  const [indices, setIndices] = useState(new Set<number>());
  const [menu, setMenu] = useState<RoleMenu | null>(null);
  const [draft, setDraft] = useState<{ role: "male" | "female"; name: string; targets: ReadonlySet<number> } | null>(null);
  const singleTarget = draft?.targets.size === 1 ? draft.targets.values().next().value : undefined;
  const newSinger = useMemo(() => nextSinger(project, draft?.role), [project, draft?.role]);
  const [error, setError] = useState("");
  const drag = useRef<{ origin: TimelinePoint; pointerId: number } | null>(null);
  const dragged = useRef(false);
  const [box, setBox] = useState<CSSProperties>();
  const timelineRows = useMemo(
    () => lyricTimelineRows(project, expandedTimelineRoles),
    [project, expandedTimelineRoles],
  );
  const timelineDuration = Math.max(1, project.duration);
  const tickStep = timelineTickStep(timelineDuration, timelineZoom);

  // #region Playback
  const focusTimelineAt = (pos: number) => {
    const view = timelineScroll.current;
    if (!view) return;
    timelineFollowPausedUntil.current = 0;
    view.scrollLeft = timelineScrollLeft(timelineDuration, pos, view.clientWidth, view.scrollWidth);
  };

  useEffect(() => {
    focusTimelineAt(time);
  }, [timelineZoom, timelineDuration]);

  useEffect(() => {
    if (seek) focusTimelineAt(seek.time);
  }, [seek]);

  useEffect(() => {
    const view = timelineScroll.current;
    if (!view || drag.current || indices.size || menu || draft || Date.now() < timelineFollowPausedUntil.current) return;
    view.scrollLeft = timelineFollowScrollLeft(timelineDuration, time, view.clientWidth, view.scrollWidth, view.scrollLeft);
  }, [time, timelineDuration, indices, menu, draft]);
  // #endregion

  // #region Selection
  const clearSelection = () => {
    drag.current = null;
    setBox(undefined);
    setIndices(new Set());
    setMenu(null);
    setDraft(null);
    setError("");
  };

  const cueLayout = useMemo(
    () => project.cues.map(cue => `${cue.start}:${cue.end}:${cue.singer_id || cue.role}`).join("|"),
    [project.cues],
  );
  useEffect(clearSelection, [cueLayout, disabled]);

  const startDrag = (event: PointerEvent<HTMLDivElement>) => {
    if (event.button !== 0 || !event.isPrimary) return;
    dragged.current = false;
    if (disabled || event.pointerType === "touch") return;
    clearSelection();
    const button = (event.target as Element).closest("button");
    (button || event.currentTarget).setPointerCapture(event.pointerId);
    drag.current = { origin: pointerPosition(event), pointerId: event.pointerId };
  };

  const moveDrag = (event: PointerEvent<HTMLDivElement>) => {
    if (drag.current?.pointerId !== event.pointerId) return;
    const { origin } = drag.current;
    const point = pointerPosition(event);
    const width = Math.abs(point.x - origin.x);
    const height = Math.abs(point.y - origin.y);
    if (!dragged.current && Math.max(width, height) < 4) return;
    dragged.current = true;
    setBox({ left: Math.min(point.x, origin.x), top: Math.min(point.y, origin.y), width, height });
    setIndices(cuesInBox(timelineRows, project.cues, timelineDuration / event.currentTarget.getBoundingClientRect().width, origin, point));
  };

  const openMenu = (event: MouseEvent, index?: number, mergeFrom?: string) => {
    if (disabled || (index === undefined && !indices.size && !mergeFrom)) return;
    event.preventDefault();
    event.stopPropagation();
    if (index !== undefined && !indices.has(index)) setIndices(new Set([index]));
    timelineScroll.current?.focus({ preventScroll: true });
    const rect = event.currentTarget.getBoundingClientRect();
    setMenu({ left: event.clientX || rect.left, top: event.clientY || rect.bottom, mergeFrom });
    setError("");
  };
  // #endregion

  // #region Role editing
  const singers = useMemo(() => {
    const roles = new Map<string, { role: LyricRole; name: string; color: string; count: number }>();
    for (const cue of project.cues) {
      if (!cue.singer_id || !cue.role) continue;
      const existing = roles.get(cue.singer_id);
      if (existing) existing.count++;
      else roles.set(cue.singer_id, { role: cue.role, name: singerLabel(cue, project), color: singerTimelineColor(cue, project), count: 1 });
    }
    return roles;
  }, [project.cues, project.singers]);
  const selectedIds = new Set([...indices].map(i => project.cues[i]?.singer_id));
  const source = menu?.mergeFrom ?? (selectedIds.size === 1 ? selectedIds.values().next().value : undefined);
  const singer = source ? singers.get(source) : undefined;
  const openAdd = () => {
    const first = indices.values().next().value ?? selected;
    const cue = project.cues[first];
    if (disabled || !cue) return;
    setMenu(null);
    setError("");
    setDraft({ role: cue.role === "female" ? "female" : "male", name: "", targets: indices.size ? indices : new Set([first]) });
  };
  const closeAdd = () => {
    setDraft(null);
    setError("");
  };
  const applyRole = (role: LyricRole, id?: string) => {
    if (disabled) return;
    try {
      const next = menu?.mergeFrom && id
        ? mergeSinger(project, menu.mergeFrom, id)
        : assignCueRole(project, draft?.targets ?? indices, role, id, draft?.name);
      onCommit(next);
      if (draft && !expandedTimelineRoles.includes(role)) setExpandedTimelineRoles([...expandedTimelineRoles, role]);
      clearSelection();
    } catch (cause) {
      setMenu(null);
      setError((cause as Error).message);
    }
  };
  // #endregion

  return (
    <div className="lyric-overview panel" onKeyDown={event => {
      if (event.key === "Escape" && !menu && !draft) clearSelection();
    }}>
      {error && !draft && <Alert severity="error" onClose={() => setError("")}>{error}</Alert>}
      <div className="lyric-timeline-heading">
        <div>
          <Typography variant="subtitle2">全曲时间轴鸟瞰图</Typography>
          <Typography variant="caption" color="text.secondary">
            点击色块定位 · 框选后右键调整或新增角色 · 点击角色名合并全部乐句
          </Typography>
        </div>
        <div className="lyric-timeline-toolbar">
          {indices.size > 0 && !box && (
            <>
              <Button size="small" variant="outlined" onClick={event => openMenu(event)}>
                调整所选 {indices.size} 句
              </Button>
              <IconButton size="small" aria-label="清除框选" onClick={clearSelection}>
                <CloseRounded fontSize="small" />
              </IconButton>
            </>
          )}
          <Button
            size="small"
            startIcon={<AddRounded />}
            disabled={disabled || (!indices.size && !project.cues[selected])}
            onClick={openAdd}
          >
            新增角色
          </Button>
          <IconButton
            size="small"
            aria-label="缩小时间轴"
            disabled={timelineZoom <= 1}
            onClick={() => setTimelineZoom(Math.max(1, timelineZoom / 2))}
          >
            <ZoomOutRounded fontSize="small" />
          </IconButton>
          <input
            aria-label="歌词时间轴横向缩放"
            type="range"
            min="0"
            max="4"
            step="1"
            value={Math.log2(timelineZoom)}
            onChange={(e) => setTimelineZoom(2 ** Number(e.target.value))}
          />
          <IconButton
            size="small"
            aria-label="放大时间轴"
            disabled={timelineZoom >= 16}
            onClick={() => setTimelineZoom(Math.min(16, timelineZoom * 2))}
          >
            <ZoomInRounded fontSize="small" />
          </IconButton>
          <Typography variant="caption" sx={{ minWidth: 28 }}>
            {timelineZoom}×
          </Typography>
          <Tooltip title="定位当前播放位置">
            <IconButton size="small" onClick={() => focusTimelineAt(time)}>
              <MyLocationRounded fontSize="small" />
            </IconButton>
          </Tooltip>
        </div>
      </div>

      <div className={`lyric-timeline-layout${timelineRows.some((r) => r.childCount) ? " has-singers" : ""}`}>
        <div className="lyric-timeline-labels">
          <span className="lyric-timeline-label-heading">声部</span>
          {timelineRows.map((row) => {
            const sample = project.cues[row.cueIndices[0]];
            const swatch = row.id === "harmony"
              ? HARMONY_TIMELINE_COLOR
              : row.child
                ? singerTimelineColor(sample, project)
                : project.role_colors?.[row.role] || roleColors[row.role] || "#B8CCD4";
            const labelNode = (
              <>
                <i style={{ background: swatch }} />
                <span className="lyric-timeline-label-name">{row.label}</span>
              </>
            );
            return row.childCount ? (
              <button
                key={row.id}
                type="button"
                className="lyric-timeline-label lyric-timeline-label-toggle"
                aria-expanded={expandedTimelineRoles.includes(row.role)}
                onClick={() =>
                  setExpandedTimelineRoles((prev) =>
                    prev.includes(row.role) ? prev.filter((r) => r !== row.role) : [...prev, row.role],
                  )
                }
              >
                {labelNode}
                <span className="lyric-timeline-label-count">{row.childCount}</span>
                <span className="lyric-timeline-chevron">{expandedTimelineRoles.includes(row.role) ? "▾" : "▸"}</span>
              </button>
            ) : singers.size > 1 && singers.has(row.id) ? (
              <button
                key={row.id}
                type="button"
                className="lyric-timeline-label child lyric-timeline-label-toggle"
                aria-label={`合并角色 ${row.label}`}
                title={`将「${row.label}」的全部乐句合并到其他角色`}
                disabled={disabled}
                onClick={event => openMenu(event, undefined, row.id)}
                onContextMenu={event => openMenu(event, undefined, row.id)}
              >
                {labelNode}
                <MergeRounded sx={{ ml: "auto", fontSize: 15 }} />
              </button>
            ) : (
              <div key={row.id} className={`lyric-timeline-label${row.child ? " child" : ""}`}>
                {labelNode}
              </div>
            );
          })}
        </div>

        <div
          className="lyric-timeline-scroll"
          ref={timelineScroll}
          tabIndex={-1}
          onWheel={() => {
            timelineFollowPausedUntil.current = Date.now() + 3000;
          }}
          onPointerDown={() => {
            timelineFollowPausedUntil.current = Date.now() + 3000;
          }}
        >
          <div
            className="lyric-timeline"
            tabIndex={-1}
            onPointerDown={startDrag}
            onPointerMove={moveDrag}
            onPointerUp={event => {
              if (drag.current?.pointerId !== event.pointerId) return;
              moveDrag(event);
              drag.current = null;
              setBox(undefined);
            }}
            onPointerCancel={clearSelection}
            onContextMenu={event => openMenu(event)}
            style={{ width: `${timelineZoom * 100}%`, height: RULER_HEIGHT + Math.max(1, timelineRows.length) * LANE_HEIGHT }}
          >
            {timelineRows.map((row, idx) => (
              <div key={row.id} className="lyric-timeline-lane" style={{ top: RULER_HEIGHT + idx * LANE_HEIGHT }} />
            ))}
            {Array.from({ length: Math.floor(timelineDuration / tickStep) + 1 }, (_, i) => i * tickStep).map(
              (tick) => (
                <div key={tick} className="lyric-timeline-tick" style={{ left: `${(tick / timelineDuration) * 100}%` }}>
                  <span>{formatTime(tick)}</span>
                </div>
              ),
            )}
            {timelineRows.flatMap((row, lane) =>
              row.cueIndices.map((idx) => {
                const item = project.cues[idx];
                return (
                  <Tooltip
                    key={`${row.id}-${idx}`}
                    arrow
                    title={`${singerLabel(item, project)} · ${formatTime(item.start)}–${formatTime(item.end)} · ${cueText(item)}`}
                  >
                    <button
                      type="button"
                      data-playback-passthrough=""
                      className={`lyric-timeline-segment${currentPlayingCues.includes(item) ? " playing" : ""}${
                        alignmentHighlight(item) ? ` alignment-${alignmentHighlight(item)}` : ""
                      }`}
                      aria-pressed={indices.size ? indices.has(idx) : idx === selected}
                      data-chosen={indices.has(idx) || undefined}
                      onContextMenu={event => openMenu(event, idx)}
                      onClick={event => {
                        if (event.detail && dragged.current) return;
                        clearSelection();
                        onSelect(idx);
                      }}
                      style={
                        {
                          left: `${(item.start / timelineDuration) * 100}%`,
                          width: `${((item.end - item.start) / timelineDuration) * 100}%`,
                          top: RULER_HEIGHT + 6 + lane * LANE_HEIGHT,
                          "--cue-color": singerTimelineColor(item, project),
                        } as CSSProperties
                      }
                    >
                      <span className="lyric-timeline-segment-text">{cueText(item)}</span>
                    </button>
                  </Tooltip>
                );
              }),
            )}
            {box && <div className="lyric-timeline-box" style={box} />}
            <div className="lyric-timeline-cursor" style={{ left: `${(time / timelineDuration) * 100}%` }} />
          </div>
        </div>
      </div>
      <Menu
        open={Boolean(menu)}
        anchorReference="anchorPosition"
        anchorPosition={menu ?? undefined}
        onClose={() => setMenu(null)}
        slotProps={{ list: { "aria-label": menu?.mergeFrom ? "合并整个角色" : "调整演唱角色" } }}
      >
        <ListSubheader>
          {menu?.mergeFrom && singer
            ? `将「${singer.name}」全部 ${singer.count} 句合并到`
            : `将所选 ${indices.size} 句改为`}
        </ListSubheader>
        {[...singers].filter(([id]) => id !== menu?.mergeFrom).map(([id, item]) => (
          <MenuItem key={id} onClick={() => applyRole(item.role, id)}>
            <i className="timeline-role-color" style={{ background: item.color }} />
            {item.name}
          </MenuItem>
        ))}
        {!menu?.mergeFrom && singers.size > 0 && <Divider />}
        {!menu?.mergeFrom && Object.entries(roleLabels).map(([role, label]) => (
          <MenuItem key={role} onClick={() => applyRole(role as LyricRole)}>{label}</MenuItem>
        ))}
        {!menu?.mergeFrom && <Divider />}
        {!menu?.mergeFrom && (
          <MenuItem onClick={openAdd}>
            <AddRounded fontSize="small" sx={{ mr: 1 }} />新增角色…
          </MenuItem>
        )}
        {menu && !menu.mergeFrom && singer && singers.size > 1 && (
          <MenuItem onClick={() => setMenu({ ...menu, mergeFrom: source })}>
            合并「{singer.name}」全部 {singer.count} 句…
          </MenuItem>
        )}
      </Menu>
      {draft && (
        <Dialog open onClose={closeAdd} maxWidth="xs" fullWidth>
          <form onSubmit={event => {
            event.preventDefault();
            if (newSinger) applyRole(draft.role, newSinger.id);
          }}>
            <DialogTitle>新增角色</DialogTitle>
            <DialogContent>
              <Stack spacing={2}>
                <Typography variant="body2" color="text.secondary" noWrap>
                  {singleTarget !== undefined && project.cues[singleTarget]
                    ? `第 ${singleTarget + 1} 句 · ${cueText(project.cues[singleTarget])}`
                    : `将所选 ${draft.targets.size} 句分配给新角色`}
                </Typography>
                <TextField
                  select size="small" label="声部" value={draft.role}
                  onChange={event => {
                    setDraft({ ...draft, role: event.target.value === "female" ? "female" : "male" });
                    setError("");
                  }}
                >
                  <MenuItem value="male">男声</MenuItem>
                  <MenuItem value="female">女声</MenuItem>
                </TextField>
                <TextField
                  autoFocus size="small" label="角色名称（可选）" value={draft.name}
                  slotProps={{ htmlInput: { maxLength: 40 } }}
                  helperText={newSinger && `留空使用「${newSinger.name}」`}
                  onChange={event => {
                    setDraft({ ...draft, name: event.target.value });
                    setError("");
                  }}
                />
                {!newSinger && <Alert severity="warning">角色数量已达上限，请先合并角色。</Alert>}
                {error && <Alert severity="error">{error}</Alert>}
              </Stack>
            </DialogContent>
            <DialogActions>
              <Button onClick={closeAdd}>取消</Button>
              <Button type="submit" variant="contained" disabled={disabled || !newSinger}>新增并分配</Button>
            </DialogActions>
          </form>
        </Dialog>
      )}
    </div>
  );
}

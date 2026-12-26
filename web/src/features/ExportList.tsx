import { useState } from "react";
import {
  Alert, Button, Checkbox, Dialog, DialogActions, DialogContent, DialogTitle, IconButton, Stack, Tooltip, Typography,
} from "@mui/material";
import { DeleteOutlineRounded, DownloadRounded, MicRounded } from "@mui/icons-material";
import { downloadUrl, post } from "../api";
import { singerName } from "../lyrics";
import type { Asset } from "../types";

export function exportTitle(item: Asset, project: Asset) {
  const mix = item.production?.mix;
  const lead = item.production?.count_in;
  let title = item.title;
  if (lead?.mode === "bars") {
    const length = [lead.bars && `${lead.bars} 小节`, lead.extra_beats && `${lead.extra_beats} 拍`].filter(Boolean).join(" + ");
    title = `${lead.metronome ? "预备" : "静音预备"} ${length}（${lead.beats_per_bar}/${lead.beat_unit}，${lead.bpm} BPM） · ${title}`;
  } else if (lead?.mode === "seconds") {
    title = `静音准备 ${lead.seconds} 秒 · ${title}`;
  }
  if (!mix) return title;
  const { gains = {}, singer_gains = {}, singer_solo = [], tempo = 1, key = 0 } = mix;
  let part = "当前混音";
  if ("source" in gains) part = "原唱";
  else if ("instrumental" in gains && !("vocals" in gains) && !("processed" in gains)) {
    const roles: string[] = [];
    if ("male" in gains || "female" in gains) {
      const singers = item.singers ?? project.singers;
      const ids = Object.keys({ ...singers, ...singer_gains });
      const routed = Boolean(item.stem_by_singer && Object.keys(item.stem_by_singer).length);
      const stem = (id: string) => item.stem_by_singer?.[id] ?? id.split("-")[0];
      if (!routed && !("male" in gains)) roles.push("男声");
      if (!routed && !("female" in gains)) roles.push("女声");
      for (const id of ids) {
        const voice = stem(id);
        const solo = singer_solo.some(other => stem(other) === voice);
        if (voice in gains ? singer_gains[id] === 0 || (solo && !singer_solo.includes(id)) : routed) {
          roles.push(singers?.[id] ? singerName(id, singers, ids) : id.replace("female-", "女声 ").replace("male-", "男声 "));
        }
      }
    }
    if (roles.length) part = "唱" + roles.join("、");
    else if ("male" in gains || "female" in gains) part = "原唱";
    else part = "harmony" in gains ? "带和声伴奏" : "纯伴奏";
  }
  const pitch = key === 0 ? "原调" : (key > 0 ? "+" : "") + key + " 半音";
  return [part, tempo + "×", pitch, title].join(" · ");
}

function description(item: Asset) {
  const burn = item.production?.burn_subtitles;
  const format = item.kind === "video" ? (burn == null ? "MP4" : burn ? "MP4 · 已烧录歌词" : "MP4 · 无烧录歌词")
    : item.kind === "audio" ? "WAV" : "ZIP";
  return format + " · " + new Date(item.created_at * 1000).toLocaleString("zh-CN");
}

interface Props {
  project: Asset;
  children?: React.ReactNode;
  items: Asset[];
  disabled?: boolean;
  selectedId?: string;
  onSelect?: (id: string) => void;
  onSing?: (asset: Asset) => void;
  onRefresh?: () => Promise<void>;
}

export default function ExportList({ project, items, disabled, selectedId, onSelect, onSing, onRefresh, children }: Props) {
  const [checked, setChecked] = useState<string[]>();
  const [pending, setPending] = useState<Asset[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const removable = items.filter(item => project.kind === "project" && item.source_asset_id === project.id && item.kind !== "project");
  const selected = removable.filter(item => checked?.includes(item.id));
  const locked = disabled || busy;

  const remove = async () => {
    setBusy(true);
    setError("");
    try {
      const { failed } = await post<{ failed: string[] }>(
        `/assets/${project.id}/exports/delete`, pending.map(item => item.id),
      );
      setChecked(failed.length ? failed : undefined);
      if (failed.length) setError(`有 ${failed.length} 个文件未删除，请关闭占用文件的播放器后重试。`);
      await onRefresh?.();
    } catch (cause) {
      setError((cause as Error).message);
    } finally {
      setBusy(false);
      setPending([]);
    }
  };

  return (
    <Stack spacing={1}>
      <Stack direction="row" sx={{ gap: 1, alignItems: "center", flexWrap: "wrap" }}>
        <Typography variant="subtitle2" sx={{ mr: "auto" }}>
          {onSelect ? "选择成片" : "已生成的成品"}（{items.length}）
        </Typography>
        {checked && <>
          <Button size="small" disabled={locked}
            onClick={() => setChecked(selected.length === removable.length ? [] : removable.map(item => item.id))}>
            {selected.length === removable.length ? "取消全选" : "全选"}
          </Button>
          <Button color="error" size="small" disabled={locked || !selected.length} onClick={() => setPending(selected)}>
            删除所选（{selected.length}）
          </Button>
        </>}
        {removable.length > 0 && (
          <Button size="small" disabled={locked} onClick={() => setChecked(checked ? undefined : [])}>
            {checked ? "取消" : "批量删除"}
          </Button>
        )}
      </Stack>
      {error && <Alert severity="error" onClose={() => setError("")}>{error}</Alert>}
      <div className="export-versions">
        {items.map(item => {
          const title = exportTitle(item, project);
          const detail = description(item);
          const canDelete = removable.includes(item);
          const info = <span className="export-info"><strong>{title}</strong><small>{detail}</small></span>;
          return (
            <div className="export-version" key={item.id} data-selected={checked ? checked.includes(item.id) : selectedId === item.id}>
              {checked ? (
                <label>
                  <Checkbox size="small" disabled={locked || !canDelete} checked={checked.includes(item.id)}
                    onChange={(_, value) => setChecked(value ? [...checked, item.id] : checked.filter(id => id !== item.id))} />
                  {info}
                </label>
              ) : onSelect ? (
                <label>
                  <input type="radio" name="cast_video" value={item.id} checked={selectedId === item.id}
                    disabled={locked} onChange={() => onSelect(item.id)} />
                  {info}
                </label>
              ) : info}
              {!checked && onSing && (
                <Stack direction="row" sx={{ alignItems: "center" }}>
                  {item.kind !== "bundle" && (
                    <Button size="small" startIcon={<MicRounded />} onClick={() => onSing(item)}>去欢唱</Button>
                  )}
                  <Button size="small" startIcon={<DownloadRounded />} component="a" href={downloadUrl(item.id)} download>
                    下载
                  </Button>
                </Stack>
              )}
              {!checked && canDelete && (
                <Tooltip title="删除成品">
                  <IconButton size="small" aria-label={`删除成品 ${title} ${detail}`} disabled={locked} onClick={() => setPending([item])}>
                    <DeleteOutlineRounded fontSize="small" />
                  </IconButton>
                </Tooltip>
              )}
            </div>
          );
        })}
      </div>
      {!checked && children}
      <Dialog open={pending.length > 0} onClose={() => !busy && setPending([])} maxWidth="xs" fullWidth>
        <DialogTitle>删除 {pending.length} 个成品？</DialogTitle>
        <DialogContent>
          <Typography variant="body2">将永久删除以下文件，保留工程和源素材。此操作不可撤销。</Typography>
          {pending.map(item => (
            <p key={item.id} className="export-info">{exportTitle(item, project)}<small>{description(item)}</small></p>
          ))}
        </DialogContent>
        <DialogActions>
          <Button disabled={busy} onClick={() => setPending([])}>取消</Button>
          <Button disabled={locked} color="error" variant="contained" onClick={remove}>确认删除</Button>
        </DialogActions>
      </Dialog>
    </Stack>
  );
}

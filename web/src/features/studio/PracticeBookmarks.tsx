import { useState } from "react";
import {
  Alert, Button, Dialog, DialogActions, DialogContent, DialogTitle, IconButton, Stack, TextField, Typography,
} from "@mui/material";
import { DeleteOutlineRounded, EditOutlined, PlayArrowRounded } from "@mui/icons-material";
import { formatTime } from "../../lyrics";
import { newRequestId } from "../../party";
import { practiceDelay } from "../../trackAudio";
import type { PracticeBookmark } from "../../types";

const fields = [
  ["start", "起点（秒）", 0, undefined, "any"],
  ["end", "终点（秒）", 0, undefined, "any"],
  ["rate", "速度倍率", 0.5, 1.5, "any"],
  ["repeats", "重复次数", 1, 100, 1],
  ["count_in", "预备拍数", 0, 12, 1],
  ["bpm", "预备拍 BPM", 40, 240, "any"],
  ["rest", "休息（秒）", 0, 30, "any"],
] as const;

export function updateBookmarks(items: PracticeBookmark[], draft: PracticeBookmark, duration: number) {
  const bookmark = { ...draft, name: draft.name.trim() };
  if (!bookmark.name || bookmark.name.length > 80) throw new Error("请输入 1 至 80 字的书签名称。");
  if (!(bookmark.start >= 0 && bookmark.start < bookmark.end && bookmark.end <= duration))
    throw new Error("请检查起止时间，终点须晚于起点且在歌曲时长内。");
  if (!Number.isInteger(bookmark.repeats) || bookmark.repeats < 1 || bookmark.repeats > 100)
    throw new Error("重复次数应为 1 至 100 的整数。");
  practiceDelay(bookmark, true);
  if (bookmark.id) {
    if (!items.some(item => item.id === bookmark.id)) throw new Error("该书签已移除，请重新选择。");
    return items.map(item => item.id === bookmark.id ? bookmark : item);
  }
  if (items.length >= 200) throw new Error("每首歌最多保存 200 个练习书签。");
  return [...items, { ...bookmark, id: newRequestId() }];
}

export default function PracticeBookmarks({ items, duration, loop, onPlay, onSave }: {
  items: PracticeBookmark[];
  duration: number;
  loop?: PracticeBookmark;
  onPlay: (item: PracticeBookmark) => void;
  onSave: (items: PracticeBookmark[]) => Promise<void>;
}) {
  const [query, setQuery] = useState("");
  const [editing, setEditing] = useState<PracticeBookmark>();
  const [removing, setRemoving] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const matches = items.filter(item => item.name.toLowerCase().includes(query.trim().toLowerCase()));

  const open = (item: PracticeBookmark, remove = false) => {
    setEditing(item);
    setRemoving(remove);
    setError("");
  };

  return (
    <>
      {loop && <Button size="small" sx={{ alignSelf: "start" }} onClick={() => open(loop)}>保存 A–B 为练习书签</Button>}
      {items.length > 0 && (
        <details className="practice-controls">
          <summary>练习书签（{items.length}）</summary>
          {(items.length > 5 || query) && (
            <TextField fullWidth size="small" type="search" label="查找书签" value={query}
              sx={{ mt: 1.5 }} onChange={event => setQuery(event.target.value)} />
          )}
          <div className="practice-cues">
            {!matches.length && <Typography variant="body2">没有匹配的书签</Typography>}
            {matches.map(item => (
              <Stack key={item.id} direction="row" sx={{ alignItems: "center" }}>
                <Button size="small" startIcon={<PlayArrowRounded />} sx={{ flex: 1 }} onClick={() => onPlay(item)}>
                  {item.name} · {formatTime(item.start)}–{formatTime(item.end)} · {item.rate}×
                </Button>
                <IconButton aria-label={`编辑书签 ${item.name}`} onClick={() => open(item)}><EditOutlined fontSize="small" /></IconButton>
                <IconButton aria-label={`删除书签 ${item.name}`} onClick={() => open(item, true)}><DeleteOutlineRounded fontSize="small" /></IconButton>
              </Stack>
            ))}
          </div>
        </details>
      )}
      {editing && (
        <Dialog open onClose={() => !busy && setEditing(undefined)} maxWidth="xs" fullWidth>
          <form onSubmit={async event => {
            event.preventDefault();
            if (busy) return;
            setBusy(true);
            setError("");
            try {
              const values = new FormData(event.currentTarget);
              const next = { ...editing, name: String(values.get("name")) };
              for (const [id] of fields) next[id] = Number(values.get(id));
              await onSave(removing ? items.filter(item => item.id !== editing.id) : updateBookmarks(items, next, duration));
              setEditing(undefined);
              setQuery("");
            } catch (cause) {
              setError((cause as Error).message);
            } finally {
              setBusy(false);
            }
          }}>
            <DialogTitle>{removing ? "删除练习书签？" : editing.id ? "编辑练习书签" : "新增练习书签"}</DialogTitle>
            <DialogContent dividers>
              {removing ? (
                <Typography sx={{ overflowWrap: "anywhere" }}>将移除「{editing.name}」的练习设置，保留歌曲和录音。</Typography>
              ) : (
                <fieldset disabled={busy}>
                  <TextField required fullWidth autoFocus label="书签名称" name="name" size="small" defaultValue={editing.name}
                    sx={{ mt: 1, mb: 2 }} slotProps={{ htmlInput: { maxLength: 80 } }} />
                  <div className="option-grid">
                    {fields.map(([id, label, min, max, step]) => (
                      <TextField key={id} required label={label} name={id} size="small" type="number" defaultValue={editing[id]}
                        slotProps={{ htmlInput: { min, max: max ?? duration, step } }} />
                    ))}
                  </div>
                </fieldset>
              )}
              {error && <Alert severity="error" sx={{ mt: 2 }}>{error}</Alert>}
            </DialogContent>
            <DialogActions>
              <Button disabled={busy} onClick={() => setEditing(undefined)}>取消</Button>
              <Button variant="contained" type="submit" color={removing ? "error" : "primary"} disabled={busy}>
                {removing ? "确认删除" : "保存书签"}
              </Button>
            </DialogActions>
          </form>
        </Dialog>
      )}
    </>
  );
}

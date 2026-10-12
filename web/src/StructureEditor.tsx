import { useState } from "react";
import { Alert, Button, MenuItem, Stack, TextField, Typography } from "@mui/material";
import { post } from "./api";
import { effectiveStructure, noteNames, type SongHarmony, type StructureCorrection } from "./musicTheory";

export interface StructureDraft { beats: string; meters: string; keys: string }

export default function StructureEditor({ analysis, assetId, revision, disabled, draft, onDraft, onApply }: {
  analysis: SongHarmony; assetId: string; revision: string; disabled: boolean;
  draft?: StructureDraft; onDraft: (draft?: StructureDraft) => void; onApply: (value: StructureCorrection) => void | Promise<unknown>;
}) {
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const timeline = effectiveStructure(analysis);
  if (!timeline) return null;
  const value = draft || {
    beats: timeline.beats.join("\n"),
    meters: (timeline.meter_sections || []).map(s => `${s.start} ${s.numerator}`).join("\n"),
    keys: (analysis.structure_correction?.local_keys || []).map(k => `${k.start} ${k.end} ${k.key.root} ${k.key.mode}`).join("\n"),
  };
  const rows = (text: string) => text.trim() ? text.split(/\n+/).filter(line => line.trim()).map(line => line.includes("\t") ? line.split("\t") : line.trim().split(/\s+/)) : [];
  const meters = rows(value.meters), keys = rows(value.keys);
  const updateRows = (field: "meters" | "keys", updated: string[][]) => onDraft({ ...value, [field]: updated.map(row => row.join("\t")).join("\n") });
  const updateCell = (field: "meters" | "keys", index: number, cell: number, text: string) => updateRows(field, rows(value[field]).map((row, i) => i === index ? row.map((item, j) => j === cell ? text : item) : row));
  const apply = async (confirmed: boolean) => {
    setBusy(true); setError("");
    try {
      const meters = rows(value.meters), keys = rows(value.keys);
      if (!value.beats.trim() || meters.some(r => r.length !== 2 || r.some(cell => !cell.trim())) || keys.some(r => r.length !== 4 || r.some(cell => !cell.trim()))) throw new Error("请完整填写拍点与各行字段。");
      const correction = {
        version: 1, revision: analysis.structure_correction?.revision || 1,
        beats: value.beats.trim().split(/\s+/).map(Number),
        meter_sections: meters.map(r => ({ start: Number(r[0]), numerator: Number(r[1]), denominator: 4 })),
        local_keys: keys.map(r => ({ start: Number(r[0]), end: Number(r[1]), key: { root: Number(r[2]), mode: r[3], confidence: 1, reviewed: true } })),
        confirmed,
      };
      const result = await post<StructureCorrection>(`/assets/${assetId}/harmony/structure/preview`, { revision, analysis: { structure_correction: correction } });
      await onApply(result); onDraft(undefined);
    } catch (cause) { setError((cause as Error).message); }
    finally { setBusy(false); }
  };
  return <details id="harmony-structure-editor" className="panel" style={{ padding: 20, marginBottom: 16 }}>
    <summary>拍点、小节与局部调性校正</summary>
    <Typography variant="body2" sx={{ my: 2 }}>时间均为原曲秒数。拍点可添加、删除或移动，保留零秒与歌曲末尾；首拍变化点必须落在拍点上。局部调性覆盖完整小节。</Typography>
    <fieldset disabled={disabled || busy} style={{ border: 0, padding: 0 }}>
      <Stack spacing={2}>
        <Typography variant="subtitle1">拍号变化</Typography>
        {meters.map((row, index) => <Stack key={index} direction="row" sx={{ gap: 1, flexWrap: "wrap" }}>
          <TextField size="small" type="number" label={`第 ${index + 1} 段起点（秒）`} value={row[0]} onChange={e => updateCell("meters", index, 0, e.target.value)} slotProps={{ htmlInput: { min: 0, step: .01 } }} />
          <TextField select size="small" label={`第 ${index + 1} 段拍号`} value={row[1]} onChange={e => updateCell("meters", index, 1, e.target.value)} sx={{ minWidth: 120 }}>{Array.from({ length: 11 }, (_, i) => i + 2).map(n => <MenuItem key={n} value={String(n)}>{n}/4</MenuItem>)}</TextField>
          <Button onClick={() => updateRows("meters", meters.filter((_, i) => i !== index))}>移除第 {index + 1} 段</Button>
        </Stack>)}
        <Button sx={{ alignSelf: "start" }} onClick={() => updateRows("meters", [...meters, ["0", "4"]])}>添加拍号变化</Button>
        <Typography variant="subtitle1">局部调性</Typography>
        {keys.map((row, index) => <Stack key={index} direction="row" sx={{ gap: 1, flexWrap: "wrap" }}>
          {[0, 1].map(cell => <TextField key={cell} size="small" type="number" label={`调性 ${index + 1} ${cell ? "终点" : "起点"}（秒）`} value={row[cell]} onChange={e => updateCell("keys", index, cell, e.target.value)} slotProps={{ htmlInput: { min: 0, step: .01 } }} />)}
          <TextField select size="small" label={`调性 ${index + 1} 根音`} value={row[2]} onChange={e => updateCell("keys", index, 2, e.target.value)} sx={{ minWidth: 90 }}>{noteNames.map((name, root) => <MenuItem key={name} value={String(root)}>{name}</MenuItem>)}</TextField>
          <TextField select size="small" label={`调性 ${index + 1} 调式`} value={row[3]} onChange={e => updateCell("keys", index, 3, e.target.value)} sx={{ minWidth: 100 }}><MenuItem value="major">大调</MenuItem><MenuItem value="minor">小调</MenuItem></TextField>
          <Button onClick={() => updateRows("keys", keys.filter((_, i) => i !== index))}>移除调性 {index + 1}</Button>
        </Stack>)}
        <Button sx={{ alignSelf: "start" }} onClick={() => updateRows("keys", [...keys, ["0", String(analysis.duration), String(analysis.key?.root || 0), analysis.key?.mode || "major"]])}>添加局部调性</Button>
        <details><summary>高级拍点输入</summary><TextField fullWidth multiline minRows={3} maxRows={9} label="拍点秒数（空格或换行分隔）" value={value.beats} onChange={e => onDraft({ ...value, beats: e.target.value })} /></details>
        <Stack direction="row" sx={{ gap: 1, flexWrap: "wrap" }}>
          <Button onClick={() => void apply(false)}>校验并预览小节</Button>
          <Button variant="contained" onClick={() => void apply(true)}>确认并保存结构</Button>
          <Button disabled={!draft} onClick={() => onDraft(undefined)}>还原输入</Button>
        </Stack>
      </Stack>
    </fieldset>
    {analysis.structure_correction && <Alert severity={analysis.structure_correction.confirmed ? "success" : "warning"} sx={{ mt: 2 }}>{analysis.structure_correction.bars.length} 个校正小节 · {analysis.structure_correction.confirmed ? "已确认，保存后用于制作输出" : "派生结果待确认，制作输出暂不可使用"}。原始拍点、和弦与音高证据已保留；校正后的节奏型需要重新听审。</Alert>}
    {error && <Alert severity="error" sx={{ mt: 2 }}>{error}</Alert>}
  </details>;
}

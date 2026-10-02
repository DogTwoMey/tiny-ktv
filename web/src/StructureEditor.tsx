import { useState } from "react";
import { Alert, Button, Stack, TextField, Typography } from "@mui/material";
import { post } from "./api";
import { effectiveStructure, type SongHarmony, type StructureCorrection } from "./musicTheory";

export interface StructureDraft { beats: string; meters: string; keys: string }

export default function StructureEditor({ analysis, assetId, revision, disabled, draft, onDraft, onApply }: {
  analysis: SongHarmony; assetId: string; revision: string; disabled: boolean;
  draft?: StructureDraft; onDraft: (draft?: StructureDraft) => void; onApply: (value: StructureCorrection) => void;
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
  const rows = (text: string) => text.trim() ? text.trim().split(/\n+/).map(line => line.trim().split(/\s+/)) : [];
  const apply = async (confirmed: boolean) => {
    setBusy(true); setError("");
    try {
      const meters = rows(value.meters), keys = rows(value.keys);
      if (meters.some(r => r.length !== 2) || keys.some(r => r.length !== 4)) throw new Error("请按字段说明逐行填写。");
      const correction = {
        version: 1, revision: analysis.structure_correction?.revision || 1,
        beats: value.beats.trim().split(/\s+/).map(Number),
        meter_sections: meters.map(r => ({ start: Number(r[0]), numerator: Number(r[1]), denominator: 4 })),
        local_keys: keys.map(r => ({ start: Number(r[0]), end: Number(r[1]), key: { root: Number(r[2]), mode: r[3], confidence: 1, reviewed: true } })),
        confirmed,
      };
      const result = await post<StructureCorrection>(`/assets/${assetId}/harmony/structure/preview`, { revision, analysis: { structure_correction: correction } });
      onApply(result); onDraft(undefined);
    } catch (cause) { setError((cause as Error).message); }
    finally { setBusy(false); }
  };
  return <details className="panel" style={{ padding: 20, marginBottom: 16 }}>
    <summary>拍点、小节与局部调性校正</summary>
    <Typography variant="body2" sx={{ my: 2 }}>时间均为原曲秒数。拍点可添加、删除或移动，保留零秒与歌曲末尾；首拍变化点必须落在拍点上。局部调性覆盖完整小节。</Typography>
    <fieldset disabled={disabled || busy} style={{ border: 0, padding: 0 }}>
      <Stack spacing={2}>
        <TextField fullWidth multiline minRows={3} maxRows={9} label="拍点秒数（空格或换行分隔）" value={value.beats} onChange={e => onDraft({ ...value, beats: e.target.value })} />
        <TextField fullWidth multiline minRows={2} label="首拍与拍号（每行：起点秒数 每小节拍数）" helperText="例如 1 5，然后 21 3；当前每拍为四分音符。" value={value.meters} onChange={e => onDraft({ ...value, meters: e.target.value })} />
        <TextField fullWidth multiline minRows={2} label="局部调性（每行：起点 终点 根音编号 major/minor）" helperText="根音编号 C=0、C♯=1 … B=11，例如 1 21 9 minor。" value={value.keys} onChange={e => onDraft({ ...value, keys: e.target.value })} />
        <Stack direction="row" sx={{ gap: 1, flexWrap: "wrap" }}>
          <Button onClick={() => void apply(false)}>校验并预览小节</Button>
          <Button variant="contained" onClick={() => void apply(true)}>确认用于谱面与节拍器</Button>
          <Button disabled={!draft} onClick={() => onDraft(undefined)}>还原输入</Button>
        </Stack>
      </Stack>
    </fieldset>
    {analysis.structure_correction && <Alert severity={analysis.structure_correction.confirmed ? "success" : "warning"} sx={{ mt: 2 }}>{analysis.structure_correction.bars.length} 个校正小节 · {analysis.structure_correction.confirmed ? "已确认，保存后用于制作输出" : "派生结果待确认，制作输出暂不可使用"}。原始拍点、和弦与音高证据已保留；校正后的节奏型需要重新听审。</Alert>}
    {error && <Alert severity="error" sx={{ mt: 2 }}>{error}</Alert>}
  </details>;
}

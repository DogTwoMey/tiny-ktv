import { Alert, Stack, TextField, Typography } from "@mui/material";
import { chordLabel, chordNotes, noteNames, type ChordCandidate } from "./musicTheory";
import { displayChord, guitarShape } from "./chordExchange";

export default function ChordLearning({ chord, transpose, capo, onTranspose, onCapo }: {
  chord: ChordCandidate; transpose: number; capo: number; onTranspose: (v: number) => void; onCapo: (v: number) => void;
}) {
  let sound = chord, shapeChord = chord, error = "";
  try { sound = displayChord(chord, transpose); shapeChord = displayChord(chord, transpose - capo); }
  catch (cause) { error = (cause as Error).message; }
  let shape: (number | null)[] | null = null;
  try { if (!error) shape = guitarShape(shapeChord); } catch (cause) { error = (cause as Error).message; }
  const notes = chordNotes(sound), shapeNotes = chordNotes(shapeChord);
  return <details style={{ marginTop: 16 }}><summary>显示移调与乐器组成音</summary><Stack spacing={2} sx={{ mt: 2 }}>
    <Stack direction="row" sx={{ gap: 2, flexWrap: "wrap" }}>
      <TextField label="显示移调（半音）" type="number" size="small" value={transpose} slotProps={{ htmlInput: { min: -12, max: 12, step: 1 } }} onChange={e => { const n = Number(e.target.value); if (Number.isInteger(n) && Math.abs(n) <= 12) onTranspose(n); }} />
      <TextField label="Capo 品位" type="number" size="small" value={capo} slotProps={{ htmlInput: { min: 0, max: 12, step: 1 } }} onChange={e => { const n = Number(e.target.value); if (Number.isInteger(n) && n >= 0 && n <= 12) onCapo(n); }} />
    </Stack>
    {error ? <Alert severity="warning">{error}</Alert> : <>
      <Typography>原曲和弦 {chordLabel(chord)} · 显示实际和弦 {chordLabel(sound)} · Capo {capo} 按法 {chordLabel(shapeChord)}</Typography>
      <Typography>钢琴组成音：{notes.map(n => `${noteNames[n % 12]}${Math.floor(n / 12) - 1}`).join(" · ") || "未确定"}</Typography>
      <Stack direction="row" sx={{ gap: .5, flexWrap: "wrap" }} aria-label="钢琴十二音级">{noteNames.map((name, i) => <span key={name} style={{ padding: "12px 8px", border: "1px solid currentColor", fontWeight: notes.some(n => n % 12 === i) ? 700 : 400, background: notes.some(n => n % 12 === i) ? "rgba(78,156,131,.25)" : undefined }}>{name}{notes.some(n => n % 12 === i) ? " ●" : ""}</span>)}</Stack>
      <Typography>标准调弦 E A D G B E · 六弦 → 一弦：{shape ? shape.map(f => f === null ? "×" : String(f)).join(" · ") : `指型表暂无 ${chordLabel(shapeChord)}，可按组成音 ${shapeNotes.map(n => noteNames[n % 12]).join(" · ") || "听审"} 选用指法。`}</Typography>
    </>}
    <Typography variant="caption">显示移调用于谱面与乐器学习；原曲、已保存分析和试听音高保持原调。Capo 按法加品位后对应显示实际和弦。</Typography>
  </Stack></details>;
}

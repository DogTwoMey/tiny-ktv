import { useState } from "react";
import { Alert, Button, Checkbox, CircularProgress, FormControlLabel, Stack, Typography } from "@mui/material";
import { api, post } from "./api";

interface StorageSnapshot {
  directories: Record<string, string>; bytes: Record<string, number>; unreadable: Record<string, number>; free_bytes: number; busy: boolean; cleanup_revision: string;
  candidates: { path: string; bytes: number }[]; recoveries: { id: string; created_at: number; status: string }[];
}

export default function StoragePanel() {
  const [snapshot, setSnapshot] = useState<StorageSnapshot>();
  const [selected, setSelected] = useState<string[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const run = async (action?: () => Promise<unknown>) => {
    setBusy(true); setError("");
    try { if (action) await action(); setSnapshot(await api<StorageSnapshot>("/maintenance/storage")); setSelected([]); }
    catch (cause) { setError((cause as Error).message); }
    finally { setBusy(false); }
  };
  return <section className="panel" style={{ padding: 20, marginBottom: 20 }}><Typography variant="h6">数据位置与可恢复清理</Typography>
    <Typography variant="body2" color="text.secondary" sx={{ my: 1 }}>先查看容量与未引用文件。清理会移动到恢复目录；完整歌曲备份可在制作工作台的「导出与成片」页打包工程 ZIP。</Typography>
    <Button variant="outlined" size="small" startIcon={busy ? <CircularProgress size={15} /> : undefined} disabled={busy} onClick={() => void run()}>{busy ? "正在扫描存储目录…" : "查看容量与清理预览"}</Button>
    {snapshot && <><Typography sx={{ mt: 2 }}>数据盘剩余 {(snapshot.free_bytes / 1024 ** 3).toFixed(1)} GiB</Typography><Typography variant="caption">目录占用为扫描估算，符号链接与 Windows 重解析点不纳入统计。</Typography><dl>{Object.entries(snapshot.directories).map(([name, path]) => <div key={name}><dt>{name} · {(snapshot.bytes[name] / 1024 ** 2).toFixed(1)} MiB{snapshot.unreadable[name] > 0 ? ` · ${snapshot.unreadable[name]} 项未能读取` : ""}</dt><dd style={{ overflowWrap: "anywhere" }}>{path}</dd></div>)}</dl>
      {snapshot.busy ? <Alert severity="info">有运行中的任务，清理暂不可用。</Alert> : <Stack>{snapshot.candidates.map(file => <FormControlLabel key={file.path} sx={{ overflowWrap: "anywhere" }} label={`${file.path} · ${(file.bytes / 1024 ** 2).toFixed(1)} MiB`} control={<Checkbox checked={selected.includes(file.path)} disabled={busy} onChange={(_, checked) => setSelected(s => checked ? [...s, file.path] : s.filter(p => p !== file.path))} />} />)}<Button disabled={busy || !selected.length} onClick={() => void run(() => post("/maintenance/cleanup", { revision: snapshot.cleanup_revision, paths: selected }))}>将所选文件移入恢复目录</Button></Stack>}
      {snapshot.recoveries.map(item => <Stack key={item.id} direction="row" sx={{ alignItems: "center", flexWrap: "wrap" }}><Typography>{new Date(item.created_at * 1000).toLocaleString()} · 可恢复清理</Typography><Button disabled={busy} onClick={() => void run(() => post(`/maintenance/restore/${item.id}`))}>恢复文件</Button></Stack>)}
    </>}{error && <Alert severity="error">{error}</Alert>}
  </section>;
}

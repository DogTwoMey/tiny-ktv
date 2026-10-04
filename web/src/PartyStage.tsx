import { useEffect, useRef, useState } from "react";
import { Alert, Button, Dialog, DialogActions, DialogContent, DialogTitle, Stack, TextField, Typography } from "@mui/material";
import { api, post } from "./api";
import Player from "./Player";
import CastPanel from "./CastPanel";
import { newRequestId, moveEntry, singingStatus, type SingingEntry, type SingingQueue } from "./party";
import type { Asset, Project, Settings } from "./types";
import type { PlaybackClock } from "./output";

interface PartySession { id: string; expires: number; url?: string; qr?: string }

export default function PartyStage({ assets, queue, onQueue, settings, goLibrary, suspended, keyboardEnabled, setCurrentId }: {
  assets: Asset[]; queue?: SingingQueue; onQueue: (queue: SingingQueue) => void; settings: Settings;
  goLibrary: () => void; suspended?: boolean; keyboardEnabled?: boolean; setCurrentId: (id: string) => void;
}) {
  const [project, setProject] = useState<Project | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [editing, setEditing] = useState<SingingEntry>();
  const [gainsText, setGainsText] = useState("");
  const [sessions, setSessions] = useState<PartySession[]>([]);
  const [joining, setJoining] = useState<PartySession>();
  const [autoPlayId, setAutoPlayId] = useState("");
  const inFlight = useRef(false);
  const clock = useRef<PlaybackClock>({ time: 0, playing: false, rate: 1 });
  const current = queue?.entries.find(e => e.status === "current" || e.status === "preparing");
  const source = assets.find(a => a.id === current?.asset_id);
  const playable = assets.find(a => a.id === current?.prepared_asset_id) || (current?.prepared_asset_id ? undefined : source);
  const command = async (operation: string, values: Record<string, unknown> = {}) => {
    if (!queue || inFlight.current) return;
    inFlight.current = true; setBusy(true); setError("");
    try {
      const next = await post<SingingQueue>("/party/queue", { operation, revision: queue.revision, request_id: newRequestId(), ...values });
      onQueue(next);
      return next;
    } catch (cause) {
      setError((cause as Error).message);
      try { onQueue(await api<SingingQueue>("/party/queue")); } catch {}
    } finally { inFlight.current = false; setBusy(false); }
  };
  useEffect(() => {
    let active = true;
    setProject(null);
    if (source?.kind === "project") void api<Project>(`/assets/${source.id}/project`).then(p => { if (active) setProject(p); }).catch(cause => { if (active) setError(cause.message); });
    if (source) setCurrentId(source.id);
    return () => { active = false; };
  }, [current?.id, source?.id]);
  useEffect(() => { if (suspended) setAutoPlayId(""); }, [suspended]);
  useEffect(() => { clock.current = { time: 0, playing: false, rate: current?.rate || 1 }; }, [current?.id]);
  useEffect(() => {
    if (current?.status !== "current" || suspended) return;
    let sending = false;
    const timer = setInterval(() => {
      if (sending) return;
      sending = true;
      void post("/party/clock", { entry_id: current.id, ...clock.current }).catch(cause => setError(cause.message)).finally(() => { sending = false; });
    }, 3000);
    return () => clearInterval(timer);
  }, [current?.id, current?.status, suspended]);
  useEffect(() => { void api<PartySession[]>("/party/sessions").then(setSessions).catch(cause => setError(cause.message)); }, []);
  const end = async (operation: "finish" | "skip", advance = false) => {
    if (!current) return;
    if (advance) setAutoPlayId(queue?.entries.find(e => e.status === "queued")?.id || "");
    await command(operation, { entry_id: current.id, advance });
  };
  return <div className="stage-page page-enter">
    <div className="section-heading"><div><Typography variant="h4">欢唱舞台</Typography><Typography>演唱队列保存在主机，同一首歌可由不同演唱者点选。</Typography></div><Button onClick={goLibrary}>去曲库点歌</Button></div>
    {error && <Alert severity="error" sx={{ mb: 2 }}>{error}</Alert>}
    <div className="stage-grid"><div>
      <div className="panel" style={{ padding: 20, marginBottom: 20 }}><Typography variant="h5">{source?.title || "等待开始演唱"}</Typography><Typography>{current?.singer || "未填写演唱者"}{current ? ` · ${current.key >= 0 ? "+" : ""}${current.key} 半音 · ${current.rate}×` : ""}</Typography></div>
      {current?.status === "preparing" && <Alert severity="info">正在生成本次演唱的升降调与伴唱配方，可在任务面板查看进度。</Alert>}
      {current?.status === "current" && playable && (source?.kind !== "project" || project) && <Player key={current.id} asset={playable} project={project} settings={settings} initialTime={0} initialRate={current.rate} autoPlay={!suspended && autoPlayId === current.id} suspended={suspended} keyboardEnabled={keyboardEnabled} onClock={value => { clock.current = value; }} onEnded={() => void end("finish", settings.auto_play_next)} />}
      {current && <Stack direction="row" spacing={1} sx={{ my: 2 }}><Button disabled={busy} onClick={() => void end("finish")}>标记完唱</Button><Button disabled={busy} onClick={() => void end("skip", settings.auto_play_next)}>跳过当前</Button></Stack>}
      <CastPanel asset={current?.status === "current" ? playable : undefined} assets={assets} />
      <section className="panel" style={{ padding: 20, marginTop: 20 }}><Typography variant="h6">手机点歌</Typography>
        <Typography variant="body2" sx={{ my: 1 }}>手机与主机需在同一可达网络。使用主机的局域网连接地址打开工作室后创建加入链接。</Typography>
        <Button disabled={busy} onClick={async () => { setBusy(true); setError(""); try { const session = await post<PartySession>("/party/sessions"); setJoining(session); setSessions(s => [...s, session]); } catch (cause) { setError((cause as Error).message); } finally { setBusy(false); } }}>创建来宾会话</Button>
        {joining?.qr && <div><img src={joining.qr} alt="来宾点歌二维码" width={200} height={200} /><TextField fullWidth label="来宾加入链接" value={joining.url} slotProps={{ input: { readOnly: true } }} /></div>}
        {sessions.map(s => <Stack direction="row" key={s.id} sx={{ alignItems: "center", mt: 1 }}><Typography variant="body2">会话 {s.id.slice(0, 8)} · {new Date(s.expires * 1000).toLocaleTimeString()} 到期</Typography><Button disabled={busy} onClick={async () => { try { await api(`/party/sessions/${s.id}`, { method: "DELETE" }); setSessions(v => v.filter(item => item.id !== s.id)); if (joining?.id === s.id) setJoining(undefined); } catch (cause) { setError((cause as Error).message); } }}>结束会话</Button></Stack>)}
      </section>
    </div><section className="panel queue-panel"><Typography variant="h6">共享演唱队列</Typography>
      {!queue && <Typography role="status">正在载入队列…</Typography>}
      {queue?.entries.map((entry, index) => <div className="queue-row" key={entry.id} style={{ flexWrap: "wrap" }}>
        <div className="queue-song"><span>{index + 1}. {assets.find(a => a.id === entry.asset_id)?.title || "素材已不可用"}</span><small>{entry.singer || "未填写演唱者"} · {singingStatus[entry.status]} · {entry.key} 半音 · {entry.rate}×</small></div>
        {!entry.available && <Typography color="error">素材不可用</Typography>}
        {entry.preparation_failed && <Typography color="error">配方准备失败，可修改后重试</Typography>}
        <Stack direction="row" sx={{ gap: .5, flexWrap: "wrap" }}>
          {entry.status === "queued" && <><Button disabled={busy || !!current || !entry.available} onClick={() => { setAutoPlayId(entry.id); void command("start", { entry_id: entry.id }); }}>开始</Button><Button disabled={busy} onClick={() => { setEditing(entry); setGainsText(JSON.stringify(entry.gains, null, 2)); }}>演唱设置</Button></>}
          {entry.status === "pending" && <><Button disabled={busy || !entry.available} onClick={() => void command("approve", { entry_id: entry.id })}>接收</Button><Button disabled={busy} onClick={() => void command("reject", { entry_id: entry.id })}>拒绝</Button></>}
          <Button disabled={busy || index === 0} onClick={() => void command("reorder", { order: moveEntry(queue.entries, entry.id, -1) })}>上移</Button>
          <Button disabled={busy || index === queue.entries.length - 1} onClick={() => void command("reorder", { order: moveEntry(queue.entries, entry.id, 1) })}>下移</Button>
          <Button disabled={busy || ["current", "preparing"].includes(entry.status)} onClick={() => void command("remove", { entry_id: entry.id })}>移除</Button>
        </Stack>
      </div>)}
      <Button fullWidth sx={{ mt: 2 }} onClick={goLibrary}>继续点歌</Button>
    </section></div>
    <Dialog open={!!editing} onClose={() => { if (!busy) setEditing(undefined); }} fullWidth maxWidth="sm"><DialogTitle>本次演唱设置</DialogTitle><DialogContent><Stack spacing={2} sx={{ pt: 1 }}>
      <TextField label="演唱者" value={editing?.singer || ""} onChange={e => setEditing(v => v && { ...v, singer: e.target.value })} />
      <TextField type="number" label="半音" value={editing?.key || 0} slotProps={{ htmlInput: { min: -12, max: 12 } }} onChange={e => setEditing(v => v && { ...v, key: Number(e.target.value) })} />
      <TextField type="number" label="速度倍率" value={editing?.rate || 1} slotProps={{ htmlInput: { min: .5, max: 1.5, step: .05 } }} onChange={e => setEditing(v => v && { ...v, rate: Number(e.target.value) })} />
      <TextField multiline minRows={2} label="伴唱配方（音轨到 dB 的 JSON）" helperText={'例如 {"instrumental":0,"vocals":-12}；空对象沿用原有音频。'} value={gainsText} onChange={e => setGainsText(e.target.value)} />
    </Stack>{error && <Alert severity="error" sx={{ mt: 2 }}>{error}</Alert>}</DialogContent><DialogActions><Button disabled={busy} onClick={() => setEditing(undefined)}>取消</Button><Button disabled={busy} onClick={async () => { if (!editing) return; try { const gains = JSON.parse(gainsText); const saved = await command("update", { entry_id: editing.id, entry: { asset_id: editing.asset_id, singer: editing.singer, key: editing.key, rate: editing.rate, gains } }); if (saved) setEditing(undefined); } catch (cause) { setError((cause as Error).message); } }}>保存演唱设置</Button></DialogActions></Dialog>
  </div>;
}

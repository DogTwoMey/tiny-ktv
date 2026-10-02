import { useEffect, useRef, useState } from "react";
import { Alert, Button, CircularProgress, Stack, Typography } from "@mui/material";
import { api } from "./api";
import Player from "./Player";
import RecordingReview from "./RecordingReview";
import type { PlaybackClock } from "./output";
import { songContext } from "./workspace";
import type { Asset, Job, PracticeBookmark, Project, Settings } from "./types";

export default function Practice({ asset, settings, onEdit, jobs, onJob }: { asset: Asset; settings: Settings; onEdit: () => void; jobs: Job[]; onJob: (job: Job) => void }) {
  const clock = useRef<PlaybackClock>({ time: 0, playing: false, rate: 1 });
  const [project, setProject] = useState<Project>();
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [reviewPlaying, setReviewPlaying] = useState(false);
  const [message, setMessage] = useState("");
  const generation = useRef(0);
  const saving = useRef(false);
  const load = async () => {
    const request = ++generation.current;
    setError("");
    try { const value = await api<Project>(`/assets/${asset.id}/project`); if (request === generation.current) setProject(value); }
    catch (cause) { if (request === generation.current) setError((cause as Error).message); }
  };
  useEffect(() => { void load(); return () => { generation.current++; }; }, [asset.id]);
  const saveBookmarks = async (bookmarks: PracticeBookmark[]) => {
    if (!project || saving.current) return;
    saving.current = true; setBusy(true); setError("");
    try { const value = await api<Project>(`/assets/${asset.id}/edits`, { method: "PUT", body: JSON.stringify({ revision: project.revision, practice_bookmarks: bookmarks }) }); setProject(value); setMessage("练习书签已保存到工程，可随工程 ZIP 携带。"); }
    catch (cause) { setError((cause as Error).message); }
    finally { saving.current = false; setBusy(false); }
  };
  return <section className="page-enter">
    <Stack direction="row" sx={{ gap: 1, justifyContent: "space-between", flexWrap: "wrap", mb: 2 }}><Typography variant="h5">{asset.title} · 逐句练习</Typography><Button onClick={onEdit}>编辑当前歌词</Button></Stack>
    {error && <Alert severity="error" action={<Button onClick={() => void load()}>重新载入</Button>}>{error}</Alert>}
    {message && <Alert severity="success" onClose={() => setMessage("")}>{message}</Alert>}
    {!project ? <Stack direction="row" spacing={2}><CircularProgress size={20} /><Typography>正在读取歌词与音轨…</Typography></Stack> : <><Player asset={asset} project={project} settings={settings} suspended={reviewPlaying} initialTime={songContext(asset.id).time} onClock={value => { clock.current = value; }} onSavePractice={bookmarks => void saveBookmarks(bookmarks)} practiceSaving={busy} /><RecordingReview asset={asset} project={project} jobs={jobs} onJob={onJob} clock={clock} onReplay={setReviewPlaying} /></>}
  </section>;
}

import { useEffect, useRef, useState } from "react";
import { newRequestId, singingStatus } from "./party";

interface Song { id: string; title: string; kind: string }
interface GuestState { expires: number; current: { singer: string } | null; requests: { id: string; asset_id: string; singer: string; status: keyof typeof singingStatus; wait_seconds?: number | null }[] }

export default function Guest() {
  const credentials = useRef<{ token: string; id: string } | null>(null);
  if (!credentials.current) {
    const token = new URLSearchParams(location.hash.slice(1)).get("guest");
    if (token && token !== sessionStorage.getItem("biliktv-guest-token")) sessionStorage.removeItem("biliktv-guest-name");
    if (token) { sessionStorage.setItem("biliktv-guest-token", token); history.replaceState(null, "", location.pathname + location.search); }
    const id = sessionStorage.getItem("biliktv-guest-id") || newRequestId(); sessionStorage.setItem("biliktv-guest-id", id);
    credentials.current = { token: token || sessionStorage.getItem("biliktv-guest-token") || "", id };
  }
  const [songs, setSongs] = useState<Song[]>([]);
  const [state, setState] = useState<GuestState>();
  const [search, setSearch] = useState("");
  const [singer, setSinger] = useState(() => sessionStorage.getItem("biliktv-guest-name") || "");
  useEffect(() => { sessionStorage.setItem("biliktv-guest-name", singer); }, [singer]);
  const [song, setSong] = useState("");
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState(false);
  const pending = useRef<{ asset_id: string; singer: string; request_id: string } | null>(null);
  useEffect(() => {
    const join = () => { const token = new URLSearchParams(location.hash.slice(1)).get("guest"); if (token && token !== credentials.current?.token) location.reload(); };
    window.addEventListener("hashchange", join);
    return () => window.removeEventListener("hashchange", join);
  }, []);
  const request = async <T,>(path: string, body?: unknown): Promise<T> => {
    const response = await fetch(`/api/party/guest/${path}`, { method: body ? "POST" : "GET", cache: "no-store", headers: {
      "X-Guest-Token": credentials.current!.token, "X-Guest-ID": credentials.current!.id, ...(body ? { "Content-Type": "application/json" } : {}),
    }, body: body ? JSON.stringify(body) : undefined });
    const result = await response.json();
    if (!response.ok) throw new Error(typeof result.detail === "string" ? result.detail : "点歌暂时不可用");
    return result;
  };
  useEffect(() => {
    let active = true, loading = false;
    const refresh = async () => {
      if (loading) return;
      loading = true;
      try { const [catalog, snapshot] = await Promise.all([request<Song[]>("catalog"), request<GuestState>("state")]); if (active) { setSongs(catalog); setState(snapshot); setError(""); } }
      catch (cause) { if (active) setError((cause as Error).message); }
      finally { loading = false; }
    };
    void refresh(); const timer = setInterval(() => void refresh(), 3500);
    return () => { active = false; clearInterval(timer); };
  }, []);
  const submit = async () => {
    setBusy(true); setError(""); setMessage("");
    pending.current ||= { asset_id: song, singer, request_id: newRequestId() };
    try { await request("requests", pending.current); pending.current = null; setSong(""); setMessage("已提交，等待主持人接收。"); setState(await request<GuestState>("state")); }
    catch (cause) { setError((cause as Error).message); }
    finally { setBusy(false); }
  };
  return <main className="guest-page" style={{ maxWidth: 640, padding: 24, margin: "auto" }}>
    <h1>手机点歌</h1><p>选择歌曲、填写名字，主持人接收后加入演唱队列。</p>
    {error && <p role="alert">{error}</p>}{message && <p role="status">{message}</p>}
    <form onSubmit={e => { e.preventDefault(); void submit(); }} style={{ display: "grid", gap: 16 }}>
      <label>演唱者<input style={{ width: "100%" }} maxLength={80} value={singer} disabled={busy || !!pending.current} onChange={e => setSinger(e.target.value)} /></label>
      <label>搜索歌曲<input style={{ width: "100%" }} value={search} onChange={e => setSearch(e.target.value)} /></label>
      <fieldset disabled={busy || !!pending.current} style={{ border: 0, padding: 0, display: "grid", gap: 8 }}><legend>选择歌曲</legend>
        {songs.filter(s => s.title.toLocaleLowerCase().includes(search.toLocaleLowerCase())).map(s => <label key={s.id} style={{ border: "1px solid #8998a8", borderRadius: 8, padding: 14, cursor: "pointer" }}><input type="radio" name="song" value={s.id} checked={song === s.id} onChange={() => setSong(s.id)} /> {s.title}</label>)}
        {!songs.some(s => s.title.toLocaleLowerCase().includes(search.toLocaleLowerCase())) && <p>没有匹配歌曲，请调整搜索。</p>}
      </fieldset>
      <button disabled={busy || !song || !state}>{busy ? "提交中…" : pending.current ? "重试同一请求" : "提交点歌"}</button>
    </form>
    <h2>我的点歌</h2>{state?.current && <p>当前演唱：{state.current.singer || "未填写演唱者"}</p>}
    {state?.requests.map(r => <p key={r.id}>{songs.find(s => s.id === r.asset_id)?.title || "歌曲"} · {singingStatus[r.status]}{r.wait_seconds != null ? ` · 预计 ${Math.ceil(r.wait_seconds / 60)} 分钟` : ""}</p>)}
    {state && <p>会话有效期至 {new Date(state.expires * 1000).toLocaleString()}</p>}
  </main>;
}

import { useCallback, useEffect, useRef, useState } from "react";
import { ApiError } from "./api";
import { newRequestId, singingStatus } from "./party";
import "./guest.css";

// #region Guest Session & API Client
export interface GuestCredentials {
  token: string;
  id: string;
}

export interface GuestJob {
  id: string;
  title: string;
  operation: string;
  stage: string;
  created_at: number;
  status: "queued" | "running" | "review" | "completed" | "failed" | "cancelled";
}

export const guestJobStatus = {
  queued: "排队中",
  running: "处理中",
  review: "待复核",
  completed: "已完成",
  failed: "失败",
  cancelled: "已取消",
};

// Extract the guest token from the URL fragment into sessionStorage and persist a device ID.
export function guestCredentials(): GuestCredentials {
  const token = new URLSearchParams(location.hash.slice(1)).get("guest");
  if (token && token !== sessionStorage.getItem("biliktv-guest-token")) {
    sessionStorage.removeItem("biliktv-guest-name");
  }
  if (token) {
    sessionStorage.setItem("biliktv-guest-token", token);
    history.replaceState(null, "", location.pathname + location.search);
  }
  const id = sessionStorage.getItem("biliktv-guest-id") || newRequestId();
  sessionStorage.setItem("biliktv-guest-id", id);
  return { token: token || sessionStorage.getItem("biliktv-guest-token") || "", id };
}

// Perform a guest-authenticated API request with a 12-second timeout.
export async function guestRequest<T>(credentials: GuestCredentials, path: string, body?: unknown): Promise<T> {
  const controller = new AbortController();
  const timeout = setTimeout(() => controller.abort(), 12000);
  try {
    const response = await fetch(`/api/party/guest/${path}`, {
      method: body === undefined ? "GET" : "POST",
      cache: "no-store",
      signal: controller.signal,
      headers: {
        "X-Guest-Token": credentials.token,
        "X-Guest-ID": credentials.id,
        ...(body === undefined ? {} : { "Content-Type": "application/json" }),
      },
      body: body === undefined ? undefined : JSON.stringify(body),
    });
    const result = await response.json().catch(() => ({}));
    if (!response.ok) {
      throw new ApiError(
        response.status,
        typeof result.detail === "string" ? result.detail : `请求失败 (${response.status})`,
      );
    }
    return result;
  } catch (cause) {
    if (cause instanceof ApiError) throw cause;
    throw new ApiError(0, "暂时无法连接主机，请确认同一局域网、主机服务和防火墙后重试。");
  } finally {
    clearTimeout(timeout);
  }
}

// Identify transport or server errors whose delivery outcome is indeterminate and safe to retry idempotently.
export function uncertainGuestRequest(cause: unknown) {
  return !(cause instanceof ApiError) || cause.status === 0 || cause.status === 408 || cause.status >= 500;
}
// #endregion

// #region Guest Jukebox Component
interface Song {
  id: string;
  title: string;
  kind: string;
}

interface GuestState {
  expires: number;
  current: { singer: string } | null;
  requests: {
    id: string;
    asset_id: string;
    singer: string;
    status: keyof typeof singingStatus;
    wait_seconds?: number | null;
  }[];
}

export default function Guest({ android = false }: { android?: boolean }) {
  const credentials = useRef<GuestCredentials | null>(null);
  credentials.current ||= guestCredentials();
  const [songs, setSongs] = useState<Song[]>([]);
  const [state, setState] = useState<GuestState>();
  const [jobs, setJobs] = useState<GuestJob[]>([]);
  const [tab, setTab] = useState("songs");
  const [search, setSearch] = useState("");
  const [singer, setSinger] = useState(() => sessionStorage.getItem("biliktv-guest-name") || "");
  const [song, setSong] = useState("");
  const [error, setError] = useState("");
  const [jobsError, setJobsError] = useState("");
  const [actionError, setActionError] = useState("");
  const [message, setMessage] = useState("");
  const [connected, setConnected] = useState(false);
  const [refreshing, setRefreshing] = useState(false);
  const [busy, setBusy] = useState(false);
  const pending = useRef<{ asset_id: string; singer: string; request_id: string } | null>(null);
  const loading = useRef(false);
  const mutating = useRef(false);
  const mounted = useRef(false);

  useEffect(() => {
    sessionStorage.setItem("biliktv-guest-name", singer);
  }, [singer]);

  const refresh = useCallback(async () => {
    if (loading.current) return;
    loading.current = true;
    setRefreshing(true);
    try {
      const [catalog, snapshot] = await Promise.all([
        guestRequest<Song[]>(credentials.current!, "catalog"),
        guestRequest<GuestState>(credentials.current!, "state"),
      ]);
      if (!mounted.current) return;
      setSongs(catalog);
      setState(snapshot);
      setConnected(true);
      setError("");
      try {
        const tasks = await guestRequest<GuestJob[]>(credentials.current!, "jobs");
        if (mounted.current) {
          setJobs(tasks);
          setJobsError("");
        }
      } catch (cause) {
        if (mounted.current) {
          setJobsError(
            cause instanceof ApiError && [401, 404, 405].includes(cause.status)
              ? "主机版本暂不支持任务和预渲染，请更新主机后重试。"
              : (cause as Error).message,
          );
        }
      }
    } catch (cause) {
      if (mounted.current) {
        setConnected(false);
        setError((cause as Error).message);
      }
    } finally {
      loading.current = false;
      if (mounted.current) setRefreshing(false);
    }
  }, []);

  useEffect(() => {
    mounted.current = true;
    const join = () => {
      const token = new URLSearchParams(location.hash.slice(1)).get("guest");
      if (token && token !== credentials.current?.token) location.reload();
    };
    window.addEventListener("hashchange", join);
    void refresh();
    const timer = setInterval(() => {
      if (!document.hidden) void refresh();
    }, 3500);
    const resume = () => {
      if (!document.hidden) void refresh();
    };
    document.addEventListener("visibilitychange", resume);
    return () => {
      mounted.current = false;
      clearInterval(timer);
      window.removeEventListener("hashchange", join);
      document.removeEventListener("visibilitychange", resume);
    };
  }, [refresh]);

  const showTab = (next: string) => {
    setTab(next);
    window.scrollTo(0, 0);
  };

  const submit = async () => {
    if (mutating.current || !connected || (!selected && !pending.current)) return;
    mutating.current = true;
    setBusy(true);
    setActionError("");
    setMessage("");
    pending.current ||= { asset_id: song, singer, request_id: newRequestId() };
    try {
      await guestRequest(credentials.current!, "requests", pending.current);
      pending.current = null;
      setSong("");
      setMessage(`「${selected?.title || "歌曲"}」已提交，等待主持人接收。`);
      showTab("mine");
      void refresh();
    } catch (cause) {
      if (!uncertainGuestRequest(cause)) pending.current = null;
      if (cause instanceof ApiError && cause.status === 401) {
        setConnected(false);
        setError(cause.message);
      }
      setActionError((cause as Error).message);
    } finally {
      mutating.current = false;
      setBusy(false);
    }
  };

  const prerender = async () => {
    if (mutating.current || !connected || !song || pending.current) return;
    mutating.current = true;
    setBusy(true);
    setActionError("");
    setMessage("");
    try {
      const job = await guestRequest<GuestJob>(credentials.current!, "prerender", { asset_id: song });
      setMessage(
        job.status === "completed"
          ? "预渲染已完成，可在主机曲库的工程输出中使用。"
          : "预渲染已交给主机处理，可在主机任务中查看。",
      );
      showTab("jobs");
      void refresh();
    } catch (cause) {
      if (cause instanceof ApiError && cause.status === 401) {
        setConnected(false);
        setError(cause.message);
      }
      setActionError(cause instanceof ApiError && cause.status === 404 ? "请更新主机以使用预渲染。" : (cause as Error).message);
    } finally {
      mutating.current = false;
      setBusy(false);
    }
  };

  const selected = songs.find((item) => item.id === song);
  const filtered = songs.filter((item) => item.title.toLocaleLowerCase().includes(search.trim().toLocaleLowerCase()));
  const hasOrder = !!selected || !!pending.current;
  const activeJobs = jobs.filter((job) => job.status === "queued" || job.status === "running").length;

  return (
    <main className="guest-page">
      <header className="guest-header">
        <div>
          <span className="guest-brand">tiny-ktv · 来宾</span>
          <h1>一起唱，下一首你的</h1>
        </div>
        {android && (
          <a className="guest-switch" href="biliktv://guest">
            切换主机
          </a>
        )}
      </header>
      <section className="guest-connection" aria-label="主机连接">
        <div>
          <strong>{connected ? "已连接主机" : refreshing ? "正在连接主机…" : "主机未连接"}</strong>
          <span>{location.host}</span>
        </div>
        <button type="button" disabled={refreshing} onClick={() => void refresh()}>
          {refreshing ? "刷新中…" : "刷新"}
        </button>
      </section>
      {error && (
        <p className="guest-alert" role="alert">
          {error} 数据保留为上次同步结果。
        </p>
      )}
      {message && (
        <p className="guest-notice" role="status">
          {message}
        </p>
      )}
      {actionError && !hasOrder && (
        <p className="guest-alert" role="alert">
          {actionError}
        </p>
      )}
      <nav className="guest-nav" aria-label="来宾功能">
        <button aria-current={tab === "songs" ? "page" : undefined} onClick={() => showTab("songs")}>
          点歌
        </button>
        <button aria-current={tab === "mine" ? "page" : undefined} onClick={() => showTab("mine")}>
          我的点歌{state?.requests.length ? ` · ${state.requests.length}` : ""}
        </button>
        <button aria-current={tab === "jobs" ? "page" : undefined} onClick={() => showTab("jobs")}>
          主机任务{activeJobs > 0 ? ` · ${activeJobs}` : ""}
        </button>
      </nav>
      <section hidden={tab !== "songs"} aria-label="点歌">
        <div className="guest-section-heading">
          <h2>主机曲库</h2>
          <span>{search.trim() ? `${filtered.length} / ` : ""}{songs.length} 首</span>
        </div>
        <label className="guest-search">
          搜索歌曲
          <input
            type="search"
            placeholder="输入歌名，找到想唱的那首"
            value={search}
            onChange={(event) => setSearch(event.target.value)}
          />
        </label>
        <form
          onSubmit={(event) => {
            event.preventDefault();
            void submit();
          }}
        >
          <fieldset className="guest-songs" disabled={busy || !!pending.current}>
            <legend className="guest-sr-only">选择歌曲</legend>
            {filtered.map((item, index) => (
              <label className={song === item.id ? "guest-song selected" : "guest-song"} key={item.id}>
                <input type="radio" name="song" value={item.id} checked={song === item.id} onChange={() => { setSong(item.id); setActionError(""); setMessage(""); }} />
                <span className="guest-song-number" aria-hidden="true">
                  {String(index + 1).padStart(2, "0")}
                </span>
                <span className="guest-song-title">
                  <strong>{item.title}</strong>
                  <small>{item.kind === "project" ? "歌曲工程 · 可预渲染" : item.kind === "audio" ? "音频" : "视频"}</small>
                </span>
                <span aria-hidden="true">{song === item.id ? "已选" : "选择"}</span>
              </label>
            ))}
            {!filtered.length && (
              <p className="guest-empty">
                {!state
                  ? "连接后显示主机曲库。"
                  : songs.length
                    ? "没有匹配歌曲，换个关键词试试。"
                    : "主机曲库暂无可点歌曲，请主持人先添加歌曲。"}
              </p>
            )}
          </fieldset>
          <div className="guest-order" hidden={!hasOrder}>
            <div className="guest-order-heading">
              <h3>{selected?.title || "待确认的点歌"}</h3>
              {!pending.current && (
                <button type="button" disabled={busy} onClick={() => { setSong(""); setActionError(""); }}>
                  取消选择
                </button>
              )}
            </div>
            <label>
              演唱者
              <input
                autoComplete="nickname"
                maxLength={80}
                placeholder="昵称（可选）"
                value={singer}
                disabled={busy || !!pending.current}
                onChange={(event) => setSinger(event.target.value)}
              />
            </label>
            <div className="guest-actions">
              <button className="guest-primary" disabled={busy || (!selected && !pending.current) || !connected}>
                {busy ? "处理中…" : pending.current ? "重试同一请求" : "提交点歌"}
              </button>
              <button
                type="button"
                hidden={selected?.kind !== "project"}
                disabled={busy || !!pending.current || !connected || selected?.kind !== "project" || !!jobsError}
                onClick={() => void prerender()}
              >
                预渲染伴奏
              </button>
            </div>
            <p>点歌需主持人接收。{selected?.kind === "project" && "预渲染只生成视频，不会点歌。"}</p>
            {actionError && <p className="guest-alert" role="alert">{actionError}</p>}
            {pending.current && <p role="status">上次提交结果尚未确认，请重试同一请求，不会重复点歌。</p>}
            {selected?.kind === "project" && jobsError && <p className="guest-alert">{jobsError}</p>}
          </div>
        </form>
      </section>
      <section hidden={tab !== "jobs"} aria-label="主机任务">
        <div className="guest-section-heading">
          <h2>主机任务</h2>
          <span>只读 · 自动同步</span>
        </div>
        <p className="guest-caption">查看主机所有进行中的任务及最近 20 条记录。任务详情、取消和重试请在主机操作。</p>
        {jobsError && (
          <p className="guest-alert" role="alert">
            {jobsError}
          </p>
        )}
        {!jobs.length && !jobsError && <p className="guest-empty">{state ? "主机暂无任务。" : "连接后显示主机任务。"}</p>}
        {jobs.map((job) => (
          <article className="guest-record" key={job.id}>
            <div>
              <h3>{job.title}</h3>
              <span className={`guest-status ${job.status}`}>{guestJobStatus[job.status]}</span>
            </div>
            <p>
              {job.operation} · {job.stage}
            </p>
            <small>{new Date(job.created_at * 1000).toLocaleString()}</small>
          </article>
        ))}
      </section>
      <section hidden={tab !== "mine"} aria-label="我的点歌">
        <div className="guest-section-heading">
          <h2>我的点歌</h2>
          <span>{state?.requests.length || 0} 首</span>
        </div>
        {state?.current && <p className="guest-notice">当前演唱：{state.current.singer || "未填写演唱者"}</p>}
        <button type="button" className="guest-primary" onClick={() => showTab("songs")}>
          {state?.requests.length ? "再点一首" : "去曲库点歌"}
        </button>
        {state?.requests.map((item) => (
          <article className="guest-record" key={item.id}>
            <div>
              <h3>{songs.find((candidate) => candidate.id === item.asset_id)?.title || "歌曲已从曲库移除"}</h3>
              <span className="guest-status">{singingStatus[item.status]}</span>
            </div>
            <p>
              {item.singer || "未填写演唱者"}
              {item.wait_seconds != null ? ` · 预计等待 ${Math.ceil(item.wait_seconds / 60)} 分钟` : ""}
            </p>
          </article>
        ))}
      </section>
      <footer className="guest-footer">
        {state ? `会话有效期至 ${new Date(state.expires * 1000).toLocaleString()}` : "请使用主机生成的来宾加入链接"}
        <br />
        手机与主机需保持在同一局域网
      </footer>
    </main>
  );
}
// #endregion

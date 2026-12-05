const TOKEN_KEY = "biliktv-access-token";

// Extract token from initial hash fragment into sessionStorage and scrub URL history.
export function readToken(): string {
  const rawHash = window.location.hash.slice(1);
  if (rawHash.includes("token=")) {
    const fragment = new URLSearchParams(rawHash);
    const token = fragment.get("token");
    if (token) {
      sessionStorage.setItem(TOKEN_KEY, token);
      fragment.delete("token");
      const remaining = fragment.toString();
      history.replaceState(
        history.state ?? null,
        "",
        window.location.pathname + window.location.search + (remaining ? `#${remaining}` : ""),
      );
    }
  }
  return sessionStorage.getItem(TOKEN_KEY) || "";
}

export function setToken(token: string) {
  sessionStorage.setItem(TOKEN_KEY, token.trim());
}

export class ApiError extends Error {
  constructor(
    public status: number,
    message: string,
  ) {
    super(message);
  }
}

async function parseErrorDetail(response: Response): Promise<string> {
  const text = await response.text();
  if (!text) return `请求失败 (${response.status})`;
  try {
    const body = JSON.parse(text) as { detail?: unknown; error?: unknown };
    const detail = body.detail ?? body.error;
    if (typeof detail === "string" && detail) return detail;
    if (detail !== undefined) return JSON.stringify(detail);
  } catch {
    // Non-JSON upstream/proxy response; keep bounded plain text summary.
  }
  return text.slice(0, 200);
}

async function request(path: string, options: RequestInit = {}): Promise<Response> {
  const headers = new Headers(options.headers);
  const token = readToken();
  if (token) headers.set("Authorization", `Bearer ${token}`);
  if (options.body && typeof options.body === "string" && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }
  let response: Response;
  try {
    response = await fetch(`/api${path}`, { ...options, headers });
  } catch {
    throw new ApiError(0, "暂时无法连接工作室，请确认本地服务正在运行。");
  }
  if (!response.ok) {
    throw new ApiError(response.status, await parseErrorDetail(response));
  }
  return response;
}

export async function api<T>(path: string, options: RequestInit = {}): Promise<T> {
  const response = await request(path, options);
  return response.status === 204 ? (undefined as T) : (response.json() as Promise<T>);
}

export function post<T>(path: string, body: unknown = {}) {
  return api<T>(path, { method: "POST", body: JSON.stringify(body) });
}

export function put<T>(path: string, body: unknown = {}) {
  return api<T>(path, { method: "PUT", body: JSON.stringify(body) });
}

export function del<T = void>(path: string) {
  return api<T>(path, { method: "DELETE" });
}

// Subscribe to live server state notifications over SSE with automatic fallback reconnect.
export function subscribeEvents(onEvent: (topic: string) => void): () => void {
  if (typeof EventSource === "undefined") return () => {};
  let closed = false;
  let source: EventSource | null = null;
  let retryTimer: ReturnType<typeof setTimeout> | undefined;

  const connect = () => {
    if (closed) return;
    const token = readToken();
    const query = token ? `?token=${encodeURIComponent(token)}` : "";
    source = new EventSource(`/api/events${query}`);
    source.onmessage = (event) => {
      try {
        const parsed = JSON.parse(event.data) as { topic?: string };
        if (parsed.topic) onEvent(parsed.topic);
      } catch {
        onEvent("state");
      }
    };
    source.onerror = () => {
      source?.close();
      source = null;
      if (!closed) {
        retryTimer = setTimeout(connect, 3000);
      }
    };
  };

  connect();
  return () => {
    closed = true;
    if (retryTimer) clearTimeout(retryTimer);
    source?.close();
  };
}

export function mediaUrl(assetId: string, audio = false, revision?: string) {
  const token = readToken();
  const query = new URLSearchParams();
  if (token) query.set("token", token);
  if (revision) query.set("revision", revision);
  return `/api/assets/${encodeURIComponent(assetId)}/${audio ? "audio" : "media"}?${query}`;
}

export function trackAudioUrl(assetId: string, trackId: string) {
  const token = readToken();
  const query = token ? `?token=${encodeURIComponent(token)}` : "";
  return `/api/assets/${encodeURIComponent(assetId)}/tracks/${encodeURIComponent(trackId)}/audio${query}`;
}

export function downloadUrl(assetId: string, format?: "srt" | "lrc" | "ass") {
  const query = new URLSearchParams();
  const token = readToken();
  if (token) query.set("token", token);
  if (format) query.set("format", format);
  return `/api/assets/${encodeURIComponent(assetId)}/${format ? "subtitles" : "download"}?${query}`;
}

export async function downloadSubtitles(assetId: string, format: "srt" | "lrc" | "ass") {
  const response = await request(`/assets/${encodeURIComponent(assetId)}/subtitles?format=${format}`);
  const url = URL.createObjectURL(await response.blob());
  const link = document.createElement("a");
  link.href = url;
  link.download = `lyrics.${format}`;
  document.body.append(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

export async function downloadSongAnalysis(assetId: string, revision: string) {
  const response = await request(`/assets/${encodeURIComponent(assetId)}/analysis/download?${new URLSearchParams({ revision })}`);
  const url = URL.createObjectURL(await response.blob());
  const link = document.createElement("a");
  link.href = url;
  link.download = "song-analysis.zip";
  document.body.append(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

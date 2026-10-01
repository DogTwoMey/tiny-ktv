const TOKEN_KEY = "biliktv-access-token";

// Keep pairing credentials out of URL history and persistent browser storage.
export function readToken(): string {
  const fragment = new URLSearchParams(window.location.hash.slice(1));
  const token = fragment.get("token");
  if (token) {
    sessionStorage.setItem(TOKEN_KEY, token);
    history.replaceState(
      null,
      "",
      window.location.pathname + window.location.search,
    );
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

// Normalize backend validation and transport failures for every screen.
async function request(
  path: string,
  options: RequestInit = {},
): Promise<Response> {
  const headers = new Headers(options.headers);
  const token = readToken();
  if (token) headers.set("Authorization", `Bearer ${token}`);
  if (options.body && typeof options.body === "string")
    headers.set("Content-Type", "application/json");
  let response: Response;
  try {
    response = await fetch(`/api${path}`, { ...options, headers });
  } catch {
    throw new ApiError(0, "暂时无法连接工作室，请确认服务正在运行。");
  }
  if (!response.ok) {
    const body = await response.json().catch(() => ({}));
    const detail = body.detail ?? body.error ?? `请求失败 (${response.status})`;
    throw new ApiError(
      response.status,
      typeof detail === "string" ? detail : JSON.stringify(detail),
    );
  }
  return response;
}

export async function api<T>(
  path: string,
  options: RequestInit = {},
): Promise<T> {
  const response = await request(path, options);
  return response.status === 204 ? (undefined as T) : response.json();
}

export function post<T>(path: string, body: unknown = {}) {
  return api<T>(path, { method: "POST", body: JSON.stringify(body) });
}

export function mediaUrl(assetId: string, audio = false, revision?: string) {
  const token = readToken();
  const query = new URLSearchParams();
  if (token) query.set("token", token);
  if (revision) query.set("revision", revision);
  return `/api/assets/${encodeURIComponent(assetId)}/${audio ? "audio" : "media"}?${query}`;
}

// Address an authenticated, registered project stem for browser playback.
export function trackAudioUrl(assetId: string, trackId: string) {
  const token = readToken();
  const query = token ? `?token=${encodeURIComponent(token)}` : "";
  return `/api/assets/${encodeURIComponent(assetId)}/tracks/${encodeURIComponent(trackId)}/audio${query}`;
}

// Browser downloads use the same read-only token path as the media element.
export function downloadUrl(assetId: string, format?: "srt" | "lrc" | "ass") {
  const query = new URLSearchParams();
  const token = readToken();
  if (token) query.set("token", token);
  if (format) query.set("format", format);
  return `/api/assets/${encodeURIComponent(assetId)}/${format ? "subtitles" : "download"}?${query}`;
}

// Validate the export response before offering a small subtitle file as a download.
export async function downloadSubtitles(
  assetId: string,
  format: "srt" | "lrc" | "ass",
) {
  const response = await request(
    `/assets/${encodeURIComponent(assetId)}/subtitles?format=${format}`,
  );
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
  link.href = url; link.download = "song-analysis.zip";
  document.body.append(link); link.click(); link.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

import { ApiError } from "./api";
import { newRequestId } from "./party";

export interface GuestCredentials { token: string; id: string }
export interface GuestJob {
  id: string; title: string; operation: string; stage: string; created_at: number;
  status: "queued" | "running" | "review" | "completed" | "failed" | "cancelled";
}
export const guestJobStatus = { queued: "排队中", running: "处理中", review: "待复核", completed: "已完成", failed: "失败", cancelled: "已取消" };

export function guestCredentials(): GuestCredentials {
  const token = new URLSearchParams(location.hash.slice(1)).get("guest");
  if (token && token !== sessionStorage.getItem("biliktv-guest-token")) sessionStorage.removeItem("biliktv-guest-name");
  if (token) {
    sessionStorage.setItem("biliktv-guest-token", token);
    history.replaceState(null, "", location.pathname + location.search);
  }
  const id = sessionStorage.getItem("biliktv-guest-id") || newRequestId();
  sessionStorage.setItem("biliktv-guest-id", id);
  return { token: token || sessionStorage.getItem("biliktv-guest-token") || "", id };
}

export async function guestRequest<T>(credentials: GuestCredentials, path: string, body?: unknown): Promise<T> {
  const controller = new AbortController();
  const timeout = setTimeout(() => controller.abort(), 12000);
  try {
    const response = await fetch(`/api/party/guest/${path}`, {
      method: body === undefined ? "GET" : "POST", cache: "no-store", signal: controller.signal,
      headers: { "X-Guest-Token": credentials.token, "X-Guest-ID": credentials.id,
        ...(body === undefined ? {} : { "Content-Type": "application/json" }) },
      body: body === undefined ? undefined : JSON.stringify(body),
    });
    const result = await response.json().catch(() => ({}));
    if (!response.ok) throw new ApiError(response.status, typeof result.detail === "string" ? result.detail : `请求失败 (${response.status})`);
    return result;
  } catch (cause) {
    if (cause instanceof ApiError) throw cause;
    throw new ApiError(0, "暂时无法连接主机，请确认同一局域网、主机服务和防火墙后重试。");
  } finally { clearTimeout(timeout); }
}

export function uncertainGuestRequest(cause: unknown) {
  return !(cause instanceof ApiError) || cause.status === 0 || cause.status === 408 || cause.status >= 500;
}

import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";
import Guest, { guestCredentials, guestRequest, uncertainGuestRequest } from "./Guest";
import { ApiError } from "./api";

let storage: Map<string, string>;
beforeEach(() => {
  storage = new Map();
  vi.stubGlobal("location", { hash: "#guest=guest-session", pathname: "/", search: "?page=guest", host: "192.168.1.50:8930" });
  vi.stubGlobal("history", { replaceState: vi.fn() });
  vi.stubGlobal("sessionStorage", {
    getItem: (key: string) => storage.get(key) || null,
    setItem: (key: string, value: string) => storage.set(key, value),
    removeItem: (key: string) => storage.delete(key),
  });
});
afterEach(() => { vi.unstubAllGlobals(); vi.useRealTimers(); });

it("keeps guest credentials in the session and clears the singer only for a new session", () => {
  storage.set("biliktv-guest-name", "Old singer");
  const credentials = guestCredentials();
  expect(credentials.token).toBe("guest-session");
  expect(credentials.id).toMatch(/^[a-f0-9]{32}$/);
  expect(storage.has("biliktv-guest-name")).toBe(false);
  expect(history.replaceState).toHaveBeenCalledWith(null, "", "/?page=guest");
  storage.set("biliktv-guest-name", "Same singer");
  expect(guestCredentials()).toEqual(credentials);
  expect(storage.get("biliktv-guest-name")).toBe("Same singer");
});

it("uses guest headers for tasks and rendering without an owner token or URL credentials", async () => {
  storage.set("biliktv-access-token", "owner-secret");
  const fetcher = vi.fn().mockResolvedValue(new Response('{"id":"job"}'));
  vi.stubGlobal("fetch", fetcher);
  const credentials = guestCredentials();
  await guestRequest(credentials, "jobs");
  const [url, options] = fetcher.mock.calls[0];
  expect(url).toBe("/api/party/guest/jobs");
  expect(options.method).toBe("GET");
  expect(options.headers).toEqual({ "X-Guest-Token": "guest-session", "X-Guest-ID": credentials.id });
  expect(JSON.stringify(fetcher.mock.calls)).not.toContain("owner-secret");
  await guestRequest(credentials, "prerender", { asset_id: "song" });
  expect(fetcher.mock.calls[1][1]).toMatchObject({ method: "POST", body: '{"asset_id":"song"}' });
});

it("distinguishes rejected requests from unknown outcomes and bounds connection time", async () => {
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response('{"detail":"expired"}', { status: 401 })));
  await expect(guestRequest(guestCredentials(), "state")).rejects.toMatchObject({ status: 401, message: "expired" });
  expect(uncertainGuestRequest(new ApiError(400, "invalid"))).toBe(false);
  expect(uncertainGuestRequest(new ApiError(409, "conflict"))).toBe(false);
  expect(uncertainGuestRequest(new ApiError(0, "network"))).toBe(true);
  expect(uncertainGuestRequest(new ApiError(503, "unavailable"))).toBe(true);
  vi.useFakeTimers();
  vi.stubGlobal("fetch", vi.fn((_url, options) => new Promise((_resolve, reject) => {
    options.signal.addEventListener("abort", () => reject(new Error("aborted")));
  })));
  const request = guestRequest(guestCredentials(), "catalog");
  const check = expect(request).rejects.toMatchObject({ status: 0 });
  await vi.advanceTimersByTimeAsync(12000);
  await check;
});

it("renders the shared mobile workspace and Android host switch with disconnected mutations disabled", () => {
  const html = renderToStaticMarkup(<Guest android />);
  expect(html).toContain("tiny-ktv · 来宾");
  expect(html).toContain('href="biliktv://guest"');
  expect(html).toContain('aria-label="来宾功能"');
  expect(html).toContain('aria-label="主机任务"');
  expect(html).toContain('aria-label="我的点歌"');
  expect(html.indexOf("我的点歌")).toBeLessThan(html.indexOf("主机任务"));
  expect(html).toContain('class="guest-order" hidden=""');
  expect(html).toContain('disabled="">提交点歌');
  expect(html).toContain('disabled="">预渲染伴奏');
  expect(html).not.toContain("guest-session");
  expect(renderToStaticMarkup(<Guest />)).not.toContain('href="biliktv://guest"');
});

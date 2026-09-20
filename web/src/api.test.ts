import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { api, ApiError, downloadUrl, mediaUrl, post, readToken } from "./api";

const storage = new Map<string, string>();
beforeEach(() => {
  storage.clear();
  vi.stubGlobal("window", {
    location: { hash: "#token=test-pairing-secret", pathname: "/", search: "" },
  });
  vi.stubGlobal("sessionStorage", {
    getItem: (key: string) => storage.get(key),
    setItem: (key: string, value: string) => storage.set(key, value),
  });
  vi.stubGlobal("history", { replaceState: vi.fn() });
});
afterEach(() => vi.unstubAllGlobals());

describe("authenticated studio requests", () => {
  it("moves pairing tokens from fragments into session storage and removes the fragment", () => {
    expect(readToken()).toBe("test-pairing-secret");
    expect(history.replaceState).toHaveBeenCalledWith(null, "", "/");
    expect(storage.get("biliktv-access-token")).toBe("test-pairing-secret");
  });
  it("sends mutations as authenticated JSON and media credentials only to local API paths", async () => {
    const fetcher = vi
      .fn()
      .mockResolvedValue(new Response('{"id":"job-1"}', { status: 200 }));
    vi.stubGlobal("fetch", fetcher);
    expect(await post("/jobs", { key: 0 })).toEqual({ id: "job-1" });
    const [url, options] = fetcher.mock.calls[0];
    expect(url).toBe("/api/jobs");
    expect(options.headers.get("Authorization")).toBe(
      "Bearer test-pairing-secret",
    );
    expect(options.headers.get("Content-Type")).toBe("application/json");
    expect(mediaUrl("a/b")).toBe(
      "/api/assets/a%2Fb/media?token=test-pairing-secret",
    );
    expect(downloadUrl("asset", "ass")).toBe(
      "/api/assets/asset/subtitles?token=test-pairing-secret&format=ass",
    );
  });
  it("preserves revision conflict status and rejects network errors", async () => {
    vi.stubGlobal(
      "fetch",
      vi
        .fn()
        .mockResolvedValue(
          new Response('{"detail":"revision changed"}', { status: 409 }),
        ),
    );
    await expect(api("/assets/a/project")).rejects.toMatchObject({
      status: 409,
      message: "revision changed",
    });
    vi.stubGlobal(
      "fetch",
      vi.fn().mockRejectedValue(new TypeError("Failed to fetch")),
    );
    await expect(api("/state")).rejects.toBeInstanceOf(ApiError);
  });
});

import { describe, expect, it } from "vitest";
import { assertNoUnmatchedRequests, installFakeApi } from "./fakeApi";

describe("installFakeApi", () => {
  it("refuses any URL that is not a relative /v1/ path, and logs nothing", () => {
    const api = installFakeApi([]);

    expect(() => api.fetch("https://elevenlabs.invalid/x")).toThrow();
    expect(() => api.fetch("//unpkg.com/x")).toThrow();
    expect(api.requestLog).toHaveLength(0);
  });

  it("records a /v1/ request, its cache mode and signal, and answers from its fixture", async () => {
    const api = installFakeApi([{ method: "GET", path: "/v1/health", response: { body: { status: "ok" } } }]);
    const controller = new AbortController();

    const response = await api.fetch("/v1/health", {
      method: "GET",
      cache: "no-store",
      signal: controller.signal,
    });

    expect(await response.json()).toEqual({ status: "ok" });
    expect(api.requestLog).toEqual([
      {
        method: "GET",
        path: "/v1/health",
        headers: {},
        body: null,
        cache: "no-store",
        signal: controller.signal,
      },
    ]);
  });

  it("records an unmatched /v1/ request, and the shared check fails on it", () => {
    const api = installFakeApi([]);

    expect(() => api.fetch("/v1/unrouted")).toThrow("no route");
    expect(api.unmatched).toEqual(["GET /v1/unrouted"]);
    expect(() => assertNoUnmatchedRequests()).toThrow("GET /v1/unrouted");
    // The check resets, so the shared afterEach passes.
    expect(() => assertNoUnmatchedRequests()).not.toThrow();
  });

  it("keeps a replaced fake's misses when a second fake is installed in the same test", () => {
    const first = installFakeApi([]);
    expect(() => first.fetch("/v1/first-miss")).toThrow("no route");

    const second = installFakeApi([{ method: "GET", path: "/v1/health", response: { body: {} } }]);
    expect(second.unmatched).toEqual(["GET /v1/first-miss"]);
    expect(() => assertNoUnmatchedRequests()).toThrow("GET /v1/first-miss");
    expect(() => assertNoUnmatchedRequests()).not.toThrow();
  });
});

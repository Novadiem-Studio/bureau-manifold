import { describe, expect, it } from "vitest";
import { installFakeApi } from "./fakeApi";

describe("installFakeApi", () => {
  it("refuses any URL that is not a relative /v1/ path, and logs nothing", () => {
    const api = installFakeApi([]);

    expect(() => api.fetch("https://elevenlabs.invalid/x")).toThrow();
    expect(() => api.fetch("//unpkg.com/x")).toThrow();
    expect(api.requestLog).toHaveLength(0);
  });

  it("records a /v1/ request and answers from its fixture", async () => {
    const api = installFakeApi([{ method: "GET", path: "/v1/health", response: { body: { status: "ok" } } }]);

    const response = await api.fetch("/v1/health", { method: "GET" });

    expect(await response.json()).toEqual({ status: "ok" });
    expect(api.requestLog).toEqual([{ method: "GET", path: "/v1/health", headers: {}, body: null }]);
  });
});

import { beforeEach, describe, expect, it, vi } from "vitest";
import { installFakeApi } from "../../../../tests/fakeApi";
import runsFixture from "../../../../tests/fixtures/runs.json";
import { tokenStore } from "../../auth/token";
import { ApiError, apiFetch } from "../client";
import { listRuns } from "../endpoints";

beforeEach(() => {
  tokenStore.clear();
});

describe("apiFetch", () => {
  it("sends no Authorization header before a token is set", async () => {
    const api = installFakeApi([
      { method: "GET", path: "/v1/runs?status=running&limit=50", response: { body: runsFixture } },
    ]);

    const body = await listRuns({ status: "running", limit: 50 });

    expect(body.runs[0]?.slug).toBe("atlas-login-audit");
    expect(api.requestLog).toHaveLength(1);
    expect(api.requestLog[0]?.headers).not.toHaveProperty("authorization");
  });

  it("clears the token and notifies subscribers with null on a 401", async () => {
    installFakeApi([
      { method: "GET", path: "/v1/projects", response: { status: 401, body: { error: "unauthorized" } } },
    ]);
    tokenStore.set("stale-bearer");
    const listener = vi.fn();
    const unsubscribe = tokenStore.subscribe(listener);

    const failure = apiFetch("GET", "/v1/projects");

    await expect(failure).rejects.toBeInstanceOf(ApiError);
    await expect(failure).rejects.toMatchObject({ status: 401, code: "unauthorized" });
    expect(tokenStore.get()).toBeNull();
    expect(listener).toHaveBeenCalledWith(null);
    unsubscribe();
  });

  it("sends the bearer once a token is set", async () => {
    const api = installFakeApi([{ method: "GET", path: "/v1/projects", response: { body: { projects: [] } } }]);

    tokenStore.set("test-bearer-token");
    await apiFetch("GET", "/v1/projects");

    expect(api.requestLog[0]?.headers.authorization).toBe("Bearer test-bearer-token");
  });

  it("throws on any path that is not a relative /v1/ path", async () => {
    const api = installFakeApi([]);

    // Refused by apiFetch itself, before any request: not an ApiError from a failed send.
    await expect(apiFetch("GET", "https://api.invalid/v1/runs")).rejects.toThrow(
      "relative /v1/ paths only",
    );
    await expect(apiFetch("GET", "/health")).rejects.toThrow("relative /v1/ paths only");
    expect(api.requestLog).toHaveLength(0);
  });

  it("turns a 422 into an ApiError carrying its fields", async () => {
    installFakeApi([
      {
        method: "POST",
        path: "/v1/runs",
        response: {
          status: 422,
          body: { error: "invalid_request", fields: [{ loc: ["body", "slug"], msg: "Field required" }] },
        },
      },
    ]);

    await expect(apiFetch("POST", "/v1/runs", {})).rejects.toMatchObject({
      status: 422,
      code: "invalid_request",
      fields: [{ loc: ["body", "slug"], msg: "Field required" }],
    });
  });

  it("clears the token on a 401 even when its body fails to read", async () => {
    const dropped = new TypeError("connection dropped");
    const broken = (status: number) =>
      new Response(
        new ReadableStream({
          start(controller) {
            controller.error(dropped);
          },
        }),
        { status },
      );
    installFakeApi([
      { method: "GET", path: "/v1/projects", raw: () => broken(401) },
      { method: "GET", path: "/v1/runs?status=running&limit=1", raw: () => broken(200) },
    ]);
    tokenStore.set("stale-bearer");

    await expect(apiFetch("GET", "/v1/projects")).rejects.toMatchObject({ status: 401 });
    expect(tokenStore.get()).toBeNull();

    const failure = listRuns({ status: "running", limit: 1 });
    await expect(failure).rejects.toMatchObject({ status: 200, code: "network_error" });
    await expect(failure).rejects.toHaveProperty("cause", dropped);
  });

  it("clears the token on a 401 even when the body read is aborted", async () => {
    installFakeApi([
      {
        method: "GET",
        path: "/v1/projects",
        raw: () =>
          new Response(
            new ReadableStream({
              start(controller) {
                controller.error(new DOMException("aborted", "AbortError"));
              },
            }),
            { status: 401 },
          ),
      },
    ]);
    tokenStore.set("stale-bearer");

    await expect(apiFetch("GET", "/v1/projects")).rejects.toMatchObject({ name: "AbortError" });
    expect(tokenStore.get()).toBeNull();
  });

  it("leaves a newly saved token in place when a stale in-flight request gets a 401", async () => {
    let release: (response: Response) => void = () => {};
    // Hold the response until a new token has been saved.
    const held = new Promise<Response>((resolve) => {
      release = resolve;
    });
    const api = installFakeApi([{ method: "GET", path: "/v1/projects", raw: () => held }]);
    tokenStore.set("old-bearer");

    const inFlight = apiFetch("GET", "/v1/projects");
    tokenStore.set("new-bearer");
    release(new Response(JSON.stringify({ error: "unauthorized" }), { status: 401 }));

    await expect(inFlight).rejects.toMatchObject({ status: 401 });
    expect(api.requestLog[0]?.headers.authorization).toBe("Bearer old-bearer");
    expect(tokenStore.get()).toBe("new-bearer");
  });

  it("keeps the original error as the cause when a /v1/ request has no fake route", async () => {
    const api = installFakeApi([]);

    const failure = apiFetch("GET", "/v1/unrouted");

    await expect(failure).rejects.toMatchObject({ status: 0, code: "network_error" });
    await expect(failure).rejects.toHaveProperty(
      "cause",
      expect.objectContaining({ message: "fakeApi has no route for GET /v1/unrouted" }),
    );
    // Drain it: the shared afterEach would otherwise fail this test for the unmatched route.
    expect(api.unmatched.splice(0)).toEqual(["GET /v1/unrouted"]);
  });

  it("falls back to a generic code when the error body is not a Bureau error", async () => {
    installFakeApi([{ method: "GET", path: "/v1/nowhere", response: { status: 404, body: { detail: "Not Found" } } }]);

    await expect(apiFetch("GET", "/v1/nowhere")).rejects.toMatchObject({ status: 404, code: "http_error" });
  });
});

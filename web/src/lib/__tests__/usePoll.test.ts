import { act, renderHook } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { installFakeApi, type FakeApi, type FakeRequest } from "../../../tests/fakeApi";
import telemetry from "../../../tests/fixtures/telemetry.json";
import { getTelemetry } from "../api/endpoints";
import { tokenStore } from "../auth/token";
import { usePoll } from "../usePoll";

const BASE_MS = 1000;
const GOOD = "Bearer test-bearer-token";

let hidden = false;
let unmount: (() => void) | null = null;

async function advance(ms: number) {
  await act(() => vi.advanceTimersByTimeAsync(ms));
}

function telemetryApi(reply: (request: FakeRequest) => { status: number; body: unknown }): FakeApi {
  return installFakeApi([{ method: "GET", path: "/v1/ops/telemetry", handler: reply }]);
}

// 401 until the saved bearer arrives, then whatever `afterToken` says.
function authApi(afterToken: { status: number; body: unknown }): FakeApi {
  return telemetryApi((request) =>
    request.headers.authorization === GOOD ? afterToken : { status: 401, body: { error: "unauthorized" } },
  );
}

function mount(opts: Parameters<typeof usePoll>[1]) {
  const hook = renderHook(() => usePoll(getTelemetry, opts));
  unmount = hook.unmount;
  return hook;
}

beforeEach(() => {
  vi.useFakeTimers();
  tokenStore.clear();
  hidden = false;
  Object.defineProperty(document, "hidden", { configurable: true, get: () => hidden });
});

afterEach(() => {
  unmount?.();
  unmount = null;
  vi.useRealTimers();
});

describe("usePoll", () => {
  it("polls at the base interval while healthy", async () => {
    const api = telemetryApi(() => ({ status: 200, body: telemetry }));
    const { result } = mount({ intervalMs: BASE_MS });

    await advance(0);
    expect(api.requestLog).toHaveLength(1);
    expect(result.current.data).toEqual(telemetry);
    expect(result.current.error).toBeNull();

    await advance(BASE_MS - 1);
    expect(api.requestLog).toHaveLength(1);
    await advance(1);
    expect(api.requestLog).toHaveLength(2);
  });

  it("doubles the delay on each error, up to 60 s", async () => {
    const api = telemetryApi(() => ({ status: 500, body: { error: "internal" } }));
    const { result } = mount({ intervalMs: 20000 });

    await advance(0);
    expect(api.requestLog).toHaveLength(1);
    expect(result.current.error).toMatchObject({ status: 500 });

    await advance(39999);
    expect(api.requestLog).toHaveLength(1);
    await advance(1); // 2 x 20 s
    expect(api.requestLog).toHaveLength(2);
    await advance(60000); // 4 x 20 s capped at 60 s
    expect(api.requestLog).toHaveLength(3);
    await advance(60000);
    expect(api.requestLog).toHaveLength(4);
  });

  it("AC-28: a poll backing off after a 401 loads at once on token set, with the new header, then at the base interval", async () => {
    const api = authApi({ status: 200, body: telemetry });
    const { result } = mount({ intervalMs: BASE_MS });

    // First load and two retries all 401: the backoff is now 8 x base.
    await advance(0);
    await advance(2 * BASE_MS);
    await advance(4 * BASE_MS);
    expect(api.requestLog).toHaveLength(3);
    expect(result.current.error).toMatchObject({ status: 401 });

    await act(async () => {
      tokenStore.set("test-bearer-token");
    });
    await advance(0);

    expect(api.requestLog).toHaveLength(4);
    expect(api.requestLog[3]?.headers.authorization).toBe(GOOD);
    expect(result.current.data).toEqual(telemetry);
    expect(result.current.error).toBeNull();

    await advance(BASE_MS - 1);
    expect(api.requestLog).toHaveLength(4);
    await advance(1);
    expect(api.requestLog).toHaveLength(5);
  });

  it("resets the backoff on token set even when the next load fails too", async () => {
    const api = authApi({ status: 500, body: { error: "internal" } });
    mount({ intervalMs: BASE_MS });

    await advance(0);
    await advance(2 * BASE_MS);
    await advance(4 * BASE_MS);
    await advance(8 * BASE_MS);
    expect(api.requestLog).toHaveLength(4);

    await act(async () => {
      tokenStore.set("test-bearer-token");
    });
    await advance(0);
    expect(api.requestLog).toHaveLength(5);

    // One failure since the reset: the retry comes after 2 x base, not 32 x.
    await advance(2 * BASE_MS - 1);
    expect(api.requestLog).toHaveLength(5);
    await advance(1);
    expect(api.requestLog).toHaveLength(6);
  });

  it("ignores a token clear", async () => {
    const api = telemetryApi(() => ({ status: 200, body: telemetry }));
    mount({ intervalMs: BASE_MS });
    await advance(0);

    await act(async () => {
      tokenStore.clear();
    });
    await advance(0);
    expect(api.requestLog).toHaveLength(1);
  });

  it("aborts the in-flight load when a newer one supersedes it, and on unmount", async () => {
    const api = installFakeApi([
      { method: "GET", path: "/v1/ops/telemetry", raw: () => new Promise<Response>(() => undefined) },
    ]);
    const { result, unmount: stop } = mount({ intervalMs: BASE_MS });
    await advance(0);
    const first = api.requestLog[0]?.signal;

    act(() => result.current.refresh());
    expect(first?.aborted).toBe(true);
    const second = api.requestLog[1]?.signal;
    expect(second?.aborted).toBe(false);
    expect(result.current.error).toBeNull();

    stop();
    unmount = null;
    expect(second?.aborted).toBe(true);
  });

  it("skips loads while the tab is hidden and loads at once when it shows", async () => {
    const api = telemetryApi(() => ({ status: 200, body: telemetry }));
    mount({ intervalMs: BASE_MS });
    await advance(0);

    hidden = true;
    await advance(5 * BASE_MS);
    expect(api.requestLog).toHaveLength(1);

    hidden = false;
    await act(async () => {
      document.dispatchEvent(new Event("visibilitychange"));
    });
    await advance(0);
    expect(api.requestLog).toHaveLength(2);
  });

  it("stops when stopWhen says so", async () => {
    const api = telemetryApi(() => ({ status: 200, body: telemetry }));
    mount({ intervalMs: BASE_MS, stopWhen: () => true });

    await advance(0);
    await advance(10 * BASE_MS);
    expect(api.requestLog).toHaveLength(1);
  });

  it("expires once the deadline passes, and refresh starts it again", async () => {
    const api = telemetryApi(() => ({ status: 200, body: telemetry }));
    const { result } = mount({ intervalMs: BASE_MS, deadlineMs: 2500 });

    await advance(0);
    await advance(3 * BASE_MS);
    expect(api.requestLog).toHaveLength(3); // at 0, 1 s and 2 s
    expect(result.current.expired).toBe(true);
    await advance(5 * BASE_MS);
    expect(api.requestLog).toHaveLength(3);

    act(() => result.current.refresh());
    await advance(0);
    expect(result.current.expired).toBe(false);
    expect(api.requestLog).toHaveLength(4);
  });

  it("clears expired when a restart polls again", async () => {
    const api = telemetryApi(() => ({ status: 200, body: telemetry }));
    let enabled = true;
    const hook = renderHook(() => usePoll(getTelemetry, { intervalMs: BASE_MS, deadlineMs: 1500, enabled }));
    unmount = hook.unmount;

    await advance(0);
    await advance(2 * BASE_MS);
    expect(hook.result.current.expired).toBe(true);
    const before = api.requestLog.length;

    enabled = false;
    hook.rerender();
    enabled = true;
    hook.rerender();
    await advance(0);
    expect(hook.result.current.expired).toBe(false);
    expect(api.requestLog).toHaveLength(before + 1);
  });

  it("treats an AbortError it did not cause as a failure and keeps polling", async () => {
    let calls = 0;
    const load = () => {
      calls += 1;
      return Promise.reject(new DOMException("timed out elsewhere", "AbortError"));
    };
    const hook = renderHook(() => usePoll(load, { intervalMs: BASE_MS }));
    unmount = hook.unmount;

    await advance(0);
    expect(hook.result.current.error).toBeInstanceOf(DOMException);
    expect(hook.result.current.loading).toBe(false);
    await advance(2 * BASE_MS);
    expect(calls).toBe(2);
  });

  it("restarts idle and unexpired even while the tab is hidden", async () => {
    telemetryApi(() => ({ status: 200, body: telemetry }));
    let enabled = true;
    const hook = renderHook(() => usePoll(getTelemetry, { intervalMs: BASE_MS, deadlineMs: 1500, enabled }));
    unmount = hook.unmount;
    await advance(0);
    await advance(2 * BASE_MS);
    expect(hook.result.current.expired).toBe(true);

    hidden = true;
    enabled = false;
    hook.rerender();
    enabled = true;
    hook.rerender();
    await advance(0);
    expect(hook.result.current.expired).toBe(false);
    expect(hook.result.current.loading).toBe(false);
  });

  it("does nothing while disabled", async () => {
    const api = telemetryApi(() => ({ status: 200, body: telemetry }));
    const { result } = mount({ intervalMs: BASE_MS, enabled: false });

    await advance(5 * BASE_MS);
    expect(api.requestLog).toHaveLength(0);
    expect(result.current.loading).toBe(false);
  });
});

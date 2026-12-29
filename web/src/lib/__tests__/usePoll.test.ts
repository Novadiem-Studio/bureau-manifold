import { act, renderHook } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { installFakeApi, type FakeApi, type FakeRequest } from "../../../tests/fakeApi";
import telemetry from "../../../tests/fixtures/telemetry.json";
import { getTelemetry, listProjects } from "../api/endpoints";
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

  it("expires at the deadline itself and aborts a load in flight then", async () => {
    let release: (response: Response) => void = () => undefined;
    let calls = 0;
    const api = installFakeApi([
      {
        method: "GET",
        path: "/v1/ops/telemetry",
        raw: () => {
          calls += 1;
          // The first load answers; the second hangs across the deadline.
          return calls === 1
            ? new Response(JSON.stringify(telemetry), { status: 200 })
            : new Promise<Response>((resolve) => {
                release = resolve;
              });
        },
      },
    ]);
    const { result } = mount({ intervalMs: 20000, deadlineMs: 25000 });

    await advance(0);
    await advance(20000);
    expect(api.requestLog).toHaveLength(2);
    expect(result.current.loading).toBe(true);
    const inFlight = api.requestLog[1]?.signal;

    await advance(4999);
    expect(result.current.expired).toBe(false);
    await advance(1);
    // At 25 s, though the next load would only be due at 40 s.
    expect(result.current.expired).toBe(true);
    expect(result.current.loading).toBe(false);
    expect(inFlight?.aborted).toBe(true);

    release(new Response(JSON.stringify(telemetry), { status: 200 }));
    await advance(60000);
    expect(api.requestLog).toHaveLength(2);
  });

  it("aborts, drops the old result and starts over when resetKey changes", async () => {
    let telemetryCalls = 0;
    const api = installFakeApi([
      {
        method: "GET",
        path: "/v1/ops/telemetry",
        raw: () => {
          telemetryCalls += 1;
          // The first load answers; the second is still in flight when the key changes.
          return telemetryCalls === 1
            ? new Response(JSON.stringify(telemetry), { status: 200 })
            : new Promise<Response>(() => undefined);
        },
      },
      { method: "GET", path: "/v1/projects", response: { body: { projects: [] } } },
    ]);
    let key = "telemetry";
    const hook = renderHook(() =>
      usePoll<unknown>((signal) => (key === "telemetry" ? getTelemetry(signal) : listProjects(signal)), {
        intervalMs: BASE_MS,
        resetKey: key,
      }),
    );
    unmount = hook.unmount;
    await advance(0);
    await advance(BASE_MS);
    expect(hook.result.current.data).toEqual(telemetry);
    const inFlight = api.requestLog[1]?.signal;
    expect(inFlight?.aborted).toBe(false);

    key = "projects";
    hook.rerender();
    expect(inFlight?.aborted).toBe(true);
    expect(hook.result.current.data).toBeNull();
    expect(hook.result.current.error).toBeNull();

    await advance(0);
    expect(api.requestLog.at(-1)?.path).toBe("/v1/projects");
    expect(hook.result.current.data).toEqual({ projects: [] });
  });

  it("leaves no token subscription, visibility listener or timer behind after unmount", async () => {
    telemetryApi(() => ({ status: 200, body: telemetry }));
    const original = tokenStore.subscribe.bind(tokenStore);
    let subscriptions = 0;
    const subscribe = vi.spyOn(tokenStore, "subscribe").mockImplementation((listener) => {
      subscriptions += 1;
      const off = original(listener);
      return () => {
        subscriptions -= 1;
        off();
      };
    });
    let listeners = 0;
    const add = vi.spyOn(document, "addEventListener");
    const remove = vi.spyOn(document, "removeEventListener");
    const countVisibility = () => {
      listeners =
        add.mock.calls.filter(([type]) => type === "visibilitychange").length -
        remove.mock.calls.filter(([type]) => type === "visibilitychange").length;
    };
    try {
      const { unmount: stop } = mount({ intervalMs: BASE_MS, deadlineMs: 60000 });
      await advance(0);
      countVisibility();
      expect(subscriptions).toBe(1);
      expect(listeners).toBe(1);
      expect(vi.getTimerCount()).toBe(2); // next poll + deadline

      stop();
      unmount = null;
      countVisibility();
      expect(subscriptions).toBe(0);
      expect(listeners).toBe(0);
      expect(vi.getTimerCount()).toBe(0);
    } finally {
      subscribe.mockRestore();
      add.mockRestore();
      remove.mockRestore();
    }
  });

  it("is not expired when stopWhen finished the poll before the deadline", async () => {
    const api = telemetryApi(() => ({ status: 200, body: telemetry }));
    const { result } = mount({ intervalMs: BASE_MS, stopWhen: () => true, deadlineMs: 5000 });

    await advance(0);
    expect(vi.getTimerCount()).toBe(0); // no next load and no deadline left armed
    await advance(6000);
    expect(result.current.expired).toBe(false);
    expect(api.requestLog).toHaveLength(1);
  });

  it("re-arms the deadline when refresh restarts a poll stopWhen finished", async () => {
    let stop = true;
    const api = telemetryApi(() => ({ status: 200, body: telemetry }));
    const { result } = mount({ intervalMs: BASE_MS, stopWhen: () => stop, deadlineMs: 5000 });
    await advance(0);
    await advance(6000);
    expect(result.current.expired).toBe(false);

    stop = false;
    act(() => result.current.refresh());
    await advance(0);
    expect(api.requestLog).toHaveLength(2);
    // Loads at 1 s steps after the refresh, then expires 5 s after it, not 5 s after mount.
    await advance(4999);
    expect(result.current.expired).toBe(false);
    expect(api.requestLog).toHaveLength(6);
    await advance(1);
    expect(result.current.expired).toBe(true);
    await advance(5000);
    expect(api.requestLog).toHaveLength(6);
  });

  it("does nothing while disabled", async () => {
    const api = telemetryApi(() => ({ status: 200, body: telemetry }));
    const { result } = mount({ intervalMs: BASE_MS, enabled: false });

    await advance(5 * BASE_MS);
    expect(api.requestLog).toHaveLength(0);
    expect(result.current.loading).toBe(false);
  });
});

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ELEVENLABS_WIDGET_SRC } from "../../../lib/config";
import { createWidgetLoader, type WidgetLoaderEnv } from "../loadWidget";

// An invented host: jsdom here loads no subresources, and this one could not resolve anyway. The
// default loader (the pinned URL) is never called in a test.
const SRC = "https://widget.invalid/convai.js";
const INTEGRITY = "sha384-test-integrity-value";
const TAG = "voice-widget-stub";
const TIMEOUT_MS = 5000;

class StubElement extends HTMLElement {}

// A registry the test controls: the element is defined only when `define()` is called.
function fakeRegistry() {
  let defined = false;
  const waiters: ((ctor: CustomElementConstructor) => void)[] = [];
  return {
    get: (name: string) => (defined && name === TAG ? StubElement : undefined),
    whenDefined: (name: string) =>
      new Promise<CustomElementConstructor>((resolve) => {
        if (defined && name === TAG) {
          resolve(StubElement);
        } else {
          waiters.push(resolve);
        }
      }),
    define: () => {
      defined = true;
      for (const resolve of waiters.splice(0)) {
        resolve(StubElement);
      }
    },
  };
}

function loaderWith(registry: ReturnType<typeof fakeRegistry>) {
  const env: WidgetLoaderEnv = {
    doc: document,
    registry,
    src: SRC,
    integrity: INTEGRITY,
    tag: TAG,
    defineTimeoutMs: TIMEOUT_MS,
  };
  return createWidgetLoader(env);
}

function tags(): HTMLScriptElement[] {
  return Array.from(document.head.querySelectorAll("script")).filter(
    (s) => s.getAttribute("src") === SRC,
  );
}

// Records how a promise settles without letting a rejection go unhandled.
function track(promise: Promise<void>) {
  const result: { state: "pending" | "resolved" | "rejected"; error?: unknown } = { state: "pending" };
  promise.then(
    () => {
      result.state = "resolved";
    },
    (error: unknown) => {
      result.state = "rejected";
      result.error = error;
    },
  );
  return result;
}

async function settle(ms = 0) {
  await vi.advanceTimersByTimeAsync(ms);
}

beforeEach(() => {
  vi.useFakeTimers();
});

afterEach(() => {
  for (const s of document.head.querySelectorAll("script")) {
    s.remove();
  }
  vi.useRealTimers();
});

describe("createWidgetLoader", () => {
  it("appends one pinned, integrity-checked script and resolves once the element is defined", async () => {
    const registry = fakeRegistry();
    const load = loaderWith(registry);

    const first = track(load());
    const again = load();
    expect(tags()).toHaveLength(1);
    const script = tags()[0]!;
    expect(script.async).toBe(true);
    expect(script.getAttribute("integrity")).toBe(INTEGRITY);
    expect(script.getAttribute("crossorigin")).toBe("anonymous");
    expect(again).toBe(load());

    script.dispatchEvent(new Event("load"));
    await settle();
    // Loaded but not yet defined: still waiting.
    expect(first.state).toBe("pending");
    registry.define();
    await settle();
    expect(first.state).toBe("resolved");
    expect(tags()).toHaveLength(1);
    // The pinned URL never appears in a test.
    expect(document.querySelector(`script[src="${ELEVENLABS_WIDGET_SRC}"]`)).toBeNull();
  });

  it("rejects and removes the tag when the loaded script never defines the element, then retries", async () => {
    const registry = fakeRegistry();
    const load = loaderWith(registry);

    const first = track(load());
    tags()[0]!.dispatchEvent(new Event("load"));
    await settle(TIMEOUT_MS - 1);
    expect(first.state).toBe("pending");
    await settle(1);
    expect(first.state).toBe("rejected");
    expect((first.error as Error).message).toBe("The voice widget did not start.");
    expect(tags()).toHaveLength(0);

    // The failed attempt is forgotten: a retry appends a fresh tag.
    const second = track(load());
    expect(tags()).toHaveLength(1);
    tags()[0]!.dispatchEvent(new Event("load"));
    registry.define();
    await settle();
    expect(second.state).toBe("resolved");
  });

  it("rejects and removes the tag on a load error, then retries", async () => {
    const load = loaderWith(fakeRegistry());

    const first = track(load());
    tags()[0]!.dispatchEvent(new Event("error"));
    await settle();
    expect(first.state).toBe("rejected");
    expect((first.error as Error).message).toBe("The voice widget did not load.");
    expect(tags()).toHaveLength(0);

    track(load());
    expect(tags()).toHaveLength(1);
  });

  it("appends nothing when the element is already defined", async () => {
    const registry = fakeRegistry();
    registry.define();
    const result = track(loaderWith(registry)());
    await settle();
    expect(result.state).toBe("resolved");
    expect(tags()).toHaveLength(0);
  });

  it("reuses a tag with the same src already in the head instead of adding another", async () => {
    const registry = fakeRegistry();
    const present = document.createElement("script");
    present.setAttribute("src", SRC);
    document.head.appendChild(present);

    const result = track(loaderWith(registry)());
    expect(tags()).toEqual([present]);
    registry.define();
    await settle();
    expect(result.state).toBe("resolved");
    expect(tags()).toEqual([present]);
  });
});

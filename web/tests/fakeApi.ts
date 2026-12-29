import { vi } from "vitest";

export interface FakeRequest {
  method: string;
  path: string;
  headers: Record<string, string>;
  body: unknown;
  cache: RequestCache | null;
  signal: AbortSignal | null;
}

export interface FakeResponse {
  status?: number;
  body?: unknown;
}

export interface FakeRoute {
  method: string;
  // Matched exactly, query string included, so query order matters.
  path: string;
  // A fixture response, a per-test handler that builds one from the request, or a raw Response
  // (or a promise of one) for cases a JSON body cannot express: a body stream that fails
  // mid-read, or a response held back until the test releases it.
  response?: FakeResponse;
  handler?: (request: FakeRequest) => FakeResponse;
  raw?: (request: FakeRequest) => Response | Promise<Response>;
}

export type FakeFetch = (input: string | URL, init?: RequestInit) => Promise<Response>;

export interface FakeApi {
  requestLog: FakeRequest[];
  // `METHOD path` of every /v1/ request no route matched. The shared afterEach fails the test
  // when this is not empty, so a missing fixture cannot pass as a network failure.
  unmatched: string[];
  fetch: FakeFetch;
}

let active: FakeApi | null = null;

function parseBody(body: RequestInit["body"]): unknown {
  if (typeof body !== "string") {
    return body ?? null;
  }
  try {
    return JSON.parse(body) as unknown;
  } catch {
    return body;
  }
}

/**
 * Replaces the global fetch for one test. Every request is recorded; any URL that is not a
 * relative `/v1/` path throws before it is recorded, so no test can reach a real host.
 *
 * A second install in the same test shares the first one's `unmatched` list, so a miss on the
 * replaced fake still fails the test in the shared afterEach.
 */
export function installFakeApi(routes: FakeRoute[]): FakeApi {
  const requestLog: FakeRequest[] = [];
  const unmatched: string[] = active?.unmatched ?? [];

  const fakeFetch: FakeFetch = (input, init) => {
    const path = typeof input === "string" ? input : input.toString();
    if (!path.startsWith("/v1/")) {
      throw new Error(`fakeApi refused a non-/v1/ URL: ${path}`);
    }
    const method = (init?.method ?? "GET").toUpperCase();
    const headers: Record<string, string> = {};
    new Headers(init?.headers).forEach((value, key) => {
      headers[key] = value;
    });
    const request: FakeRequest = {
      method,
      path,
      headers,
      body: parseBody(init?.body),
      cache: init?.cache ?? null,
      signal: init?.signal ?? null,
    };
    requestLog.push(request);

    const route = routes.find((r) => r.method.toUpperCase() === method && r.path === path);
    if (route === undefined) {
      unmatched.push(`${method} ${path}`);
      throw new Error(`fakeApi has no route for ${method} ${path}`);
    }
    if (route.raw) {
      return Promise.resolve(route.raw(request));
    }
    const reply = route.handler ? route.handler(request) : (route.response ?? {});
    return Promise.resolve(
      new Response(reply.body === undefined ? null : JSON.stringify(reply.body), {
        status: reply.status ?? 200,
        headers: { "content-type": "application/json" },
      }),
    );
  };

  vi.stubGlobal("fetch", fakeFetch);
  active = { requestLog, unmatched, fetch: fakeFetch };
  return active;
}

/** Throws if the current fake API saw a /v1/ request with no route; resets for the next test. */
export function assertNoUnmatchedRequests(): void {
  const misses = active?.unmatched.splice(0) ?? [];
  active = null;
  if (misses.length > 0) {
    throw new Error(`fakeApi saw requests with no route: ${misses.join(", ")}`);
  }
}

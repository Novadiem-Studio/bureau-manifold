import { vi } from "vitest";

export interface FakeRequest {
  method: string;
  path: string;
  headers: Record<string, string>;
  body: unknown;
}

export interface FakeResponse {
  status?: number;
  body?: unknown;
}

export interface FakeRoute {
  method: string;
  // Matched exactly, query string included, so query order matters.
  path: string;
  // A fixture response, or a per-test handler that builds one from the request.
  response?: FakeResponse;
  handler?: (request: FakeRequest) => FakeResponse;
}

export type FakeFetch = (input: string | URL, init?: RequestInit) => Promise<Response>;

export interface FakeApi {
  requestLog: FakeRequest[];
  fetch: FakeFetch;
}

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
 */
export function installFakeApi(routes: FakeRoute[]): FakeApi {
  const requestLog: FakeRequest[] = [];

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
    const request: FakeRequest = { method, path, headers, body: parseBody(init?.body) };
    requestLog.push(request);

    const route = routes.find((r) => r.method.toUpperCase() === method && r.path === path);
    if (route === undefined) {
      throw new Error(`fakeApi has no route for ${method} ${path}`);
    }
    const reply = route.handler ? route.handler(request) : (route.response ?? {});
    const replyStatus = reply.status ?? 200;
    return Promise.resolve(
      new Response(reply.body === undefined ? null : JSON.stringify(reply.body), {
        status: replyStatus,
        headers: { "content-type": "application/json" },
      }),
    );
  };

  vi.stubGlobal("fetch", fakeFetch);
  return { requestLog, fetch: fakeFetch };
}

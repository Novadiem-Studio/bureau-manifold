import type { FakeRoute } from "./fakeApi";

// The paths Zone 2 lists on every refresh: the inbox's one run list and the board's seven.
export const INBOX_RUNS_PATH = "/v1/runs?status=awaiting_human&limit=25";
export const BOARD_RUNS_PATHS: Readonly<Record<string, string>> = {
  queued: "/v1/runs?status=queued&limit=50",
  running: "/v1/runs?status=running&limit=50",
  awaiting_human: "/v1/runs?status=awaiting_human&limit=50",
  paused: "/v1/runs?status=paused&limit=50",
  complete: "/v1/runs?status=complete&limit=10",
  failed: "/v1/runs?status=failed&limit=10",
  cancelled: "/v1/runs?status=cancelled&limit=10",
};

/**
 * Empty answers for every Zone 2 list, for tests that render the whole Console. The fake API
 * takes the first matching route, so list a test's own routes before these.
 */
export function emptyZone2Routes(): FakeRoute[] {
  return [INBOX_RUNS_PATH, ...Object.values(BOARD_RUNS_PATHS)].map((path) => ({
    method: "GET",
    path,
    response: { body: { runs: [] } },
  }));
}

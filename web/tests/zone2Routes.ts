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

// Zone 4 loads these once on mount, next to its telemetry poll.
export const PROBES_PATH = "/v1/ops/probes";
export const ROUTING_PATH = "/v1/ops/routing";

/** Empty answers for Zone 4's probe list and routing policy. */
export function emptyZone4Routes(): FakeRoute[] {
  return [
    { method: "GET", path: PROBES_PATH, response: { body: { probes: [] } } },
    {
      method: "GET",
      path: ROUTING_PATH,
      response: { body: { routing_tiers: [], role_policies: [], escalation_rungs: [] } },
    },
  ];
}

/**
 * Empty answers for every Zone 2 list, plus Zone 4's (emptyZone4Routes), for tests that render
 * the whole Console. The fake API takes the first matching route, so list a test's own routes
 * before these.
 */
export function emptyZone2Routes(): FakeRoute[] {
  const runLists: FakeRoute[] = [INBOX_RUNS_PATH, ...Object.values(BOARD_RUNS_PATHS)].map(
    (path) => ({ method: "GET", path, response: { body: { runs: [] } } }),
  );
  return [...runLists, ...emptyZone4Routes()];
}

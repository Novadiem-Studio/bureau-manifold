import { beforeEach, describe, expect, it } from "vitest";
import { installFakeApi } from "../../../../tests/fakeApi";
import { tokenStore } from "../../auth/token";
import {
  answerInterview,
  createRun,
  decideCheckpoint,
  deleteProbe,
  finishInterview,
  getArtifact,
  getArtifactDiff,
  getRoutingPolicy,
  getRun,
  getTelemetry,
  listCheckpoints,
  listProbes,
  listProjects,
  listRuns,
  runProbes,
  sendRunMessage,
  startInterview,
  upsertProbe,
} from "../endpoints";

const runBody = { slug: "atlas-login-audit", project_slug: "atlas-service", title: "Audit the login flow" };
const answerBody = { answers: [{ slot: "outcome" as const, value: "Login is audited" }] };
const probeBody = { slug: "atlas-health", display_name: "Atlas health", target_url: "https://atlas.invalid/health" };

interface Case {
  name: string;
  method: string;
  path: string;
  body: unknown;
  call: (signal: AbortSignal) => Promise<unknown>;
}

const cases: Case[] = [
  { name: "getTelemetry", method: "GET", path: "/v1/ops/telemetry", body: null, call: (s) => getTelemetry(s) },
  { name: "listProjects", method: "GET", path: "/v1/projects", body: null, call: (s) => listProjects(s) },
  {
    name: "listRuns",
    method: "GET",
    path: "/v1/runs?status=awaiting_human&limit=25",
    body: null,
    call: (s) => listRuns({ status: "awaiting_human", limit: 25 }, s),
  },
  { name: "createRun", method: "POST", path: "/v1/runs", body: runBody, call: (s) => createRun(runBody, s) },
  {
    name: "getRun",
    method: "GET",
    path: "/v1/runs/atlas-login-audit",
    body: null,
    call: (s) => getRun("atlas-login-audit", s),
  },
  {
    name: "sendRunMessage",
    method: "POST",
    path: "/v1/runs/atlas-login-audit/messages",
    body: { message: "Pause after the build" },
    call: (s) => sendRunMessage("atlas-login-audit", "Pause after the build", s),
  },
  {
    name: "listCheckpoints",
    method: "GET",
    path: "/v1/runs/atlas-login-audit/checkpoints",
    body: null,
    call: (s) => listCheckpoints("atlas-login-audit", s),
  },
  {
    name: "decideCheckpoint",
    method: "POST",
    path: "/v1/checkpoints/7/decide",
    body: { decision: "approve" },
    call: (s) => decideCheckpoint(7, "approve", s),
  },
  { name: "startInterview", method: "POST", path: "/v1/interviews", body: runBody, call: (s) => startInterview(runBody, s) },
  {
    name: "answerInterview",
    method: "POST",
    path: "/v1/interviews/atlas-login-audit/answers",
    body: answerBody,
    call: (s) => answerInterview("atlas-login-audit", answerBody, s),
  },
  {
    name: "finishInterview",
    method: "POST",
    path: "/v1/interviews/atlas-login-audit/finish",
    body: null,
    call: (s) => finishInterview("atlas-login-audit", s),
  },
  {
    name: "getArtifact",
    method: "GET",
    path: "/v1/runs/atlas-login-audit/artifacts/spec/spec.md?version_no=2",
    body: null,
    call: (s) => getArtifact("atlas-login-audit", "spec", "spec.md", 2, s),
  },
  {
    name: "getArtifactDiff",
    method: "GET",
    path: "/v1/runs/atlas-login-audit/artifacts/spec/spec.md/diff?from_version=1&to_version=2",
    body: null,
    call: (s) => getArtifactDiff("atlas-login-audit", "spec", "spec.md", 1, 2, s),
  },
  { name: "listProbes", method: "GET", path: "/v1/ops/probes", body: null, call: (s) => listProbes(s) },
  { name: "upsertProbe", method: "POST", path: "/v1/ops/probes", body: probeBody, call: (s) => upsertProbe(probeBody, s) },
  { name: "getRoutingPolicy", method: "GET", path: "/v1/ops/routing", body: null, call: (s) => getRoutingPolicy(s) },
  { name: "runProbes", method: "POST", path: "/v1/ops/probes/run", body: null, call: (s) => runProbes(s) },
  {
    name: "deleteProbe",
    method: "DELETE",
    path: "/v1/ops/probes/atlas-health",
    body: null,
    call: (s) => deleteProbe("atlas-health", s),
  },
];

beforeEach(() => {
  tokenStore.clear();
});

describe("endpoints", () => {
  it("covers all 18 endpoint functions", () => {
    expect(new Set(cases.map((c) => c.name)).size).toBe(18);
  });

  it.each(cases)("$name sends $method $path with no-store and the caller's signal", async (c) => {
    const api = installFakeApi([{ method: c.method, path: c.path, response: { body: {} } }]);
    const controller = new AbortController();

    await c.call(controller.signal);

    expect(api.requestLog).toHaveLength(1);
    const request = api.requestLog[0];
    expect(request?.method).toBe(c.method);
    expect(request?.path).toBe(c.path);
    expect(request?.body).toEqual(c.body);
    expect(request?.cache).toBe("no-store");
    expect(request?.signal).toBe(controller.signal);
  });
});

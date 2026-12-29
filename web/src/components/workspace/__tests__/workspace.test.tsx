import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { installFakeApi, type FakeApi, type FakeRoute } from "../../../../tests/fakeApi";
import artifactV2 from "../../../../tests/fixtures/artifact-spec-v2.json";
import projects from "../../../../tests/fixtures/projects.json";
import runRatification from "../../../../tests/fixtures/run-ratification.json";
import telemetry from "../../../../tests/fixtures/telemetry.json";
import { BOARD_RUNS_PATHS, emptyZone2Routes } from "../../../../tests/zone2Routes";
import type {
  Artifact,
  Checkpoint,
  GateRun,
  Run,
  RunDetail,
  Spawn,
  Verdict,
} from "../../../lib/api/types";
import { tokenStore } from "../../../lib/auth/token";
import { Console } from "../../Console";
import { classifyDiffLines } from "../ArtifactPanel";
import { RunWorkspace } from "../RunWorkspace";

// run-ratification.json: run atlas-rate-limits, spec.md v1 (id 901) and v2 (id 902), an open
// grill (302, on v2) and an open routine checkpoint (303).
const RAT = runRatification as unknown as RunDetail;
const SLUG = RAT.run.slug;
const RUN_PATH = `/v1/runs/${SLUG}`;
const SPEC_DIFF_PATH = `/v1/runs/${SLUG}/artifacts/spec/spec.md/diff?from_version=1&to_version=2`;
const SPEC_V2_PATH = `/v1/runs/${SLUG}/artifacts/spec/spec.md?version_no=2`;
const MESSAGES_PATH = `/v1/runs/${SLUG}/messages`;
const decidePath = (id: number) => `/v1/checkpoints/${id}/decide`;

const UNIFIED_DIFF = [
  "--- spec.md v1",
  "+++ spec.md v2",
  "@@ -1,3 +1,3 @@",
  " # Spec: Rate-limit the export endpoint",
  "-A 50k-row export completes in pages.",
  "+A 50k-row export completes in pages of 5k.",
  "",
].join("\n");

function spawnRow(over: Partial<Spawn> & Pick<Spawn, "id" | "role">): Spawn {
  return {
    run_id: RAT.run.id,
    host: "worker-a",
    configured_model: "model-strong",
    actual_model: "model-strong",
    override_reason: null,
    attempt_no: 1,
    is_rework: false,
    status: "complete",
    turns: null,
    input_tokens: null,
    cache_create_tokens: null,
    cache_read_tokens: null,
    output_tokens: null,
    advisor_tokens: null,
    started_at: "2026-12-21T10:01:00+00:00",
    ended_at: null,
    ...over,
  };
}

// Counter values chosen so that no column, row or grand sum equals any single cell.
const SPAWNS: Spawn[] = [
  spawnRow({
    id: 1,
    role: "architect",
    turns: 7,
    input_tokens: 1200,
    cache_create_tokens: 300,
    cache_read_tokens: 4500,
    output_tokens: 650,
    advisor_tokens: 40,
    ended_at: "2026-12-21T10:04:00+00:00",
  }),
  spawnRow({
    id: 2,
    role: "critic",
    actual_model: "model-fallback",
    override_reason: "quota",
    attempt_no: 2,
    is_rework: true,
    turns: 11,
    input_tokens: 2100,
    cache_create_tokens: 120,
    cache_read_tokens: 9800,
    output_tokens: 870,
    advisor_tokens: 25,
    started_at: "2026-12-21T10:07:00+00:00",
    ended_at: "2026-12-21T10:08:00+00:00",
  }),
  spawnRow({ id: 3, role: "mage", status: "started", started_at: "2026-12-21T10:11:00+00:00" }),
];
const COUNTERS = [
  "turns",
  "input_tokens",
  "cache_create_tokens",
  "cache_read_tokens",
  "output_tokens",
  "advisor_tokens",
] as const;

const GATES: GateRun[] = [
  {
    id: 71,
    run_id: RAT.run.id,
    checkpoint_id: null,
    mode: "local",
    head_sha: "c0ffee0000000000000000000000000000000001",
    gate_name: "web-suite",
    exit_code: 0,
    duration_ms: 51234,
    surfaces: ["S1", "S3"],
    created_at: "2026-12-21T10:06:00+00:00",
  },
  {
    id: 72,
    run_id: RAT.run.id,
    checkpoint_id: null,
    mode: "ci",
    head_sha: "c0ffee0000000000000000000000000000000002",
    gate_name: "tree-clean",
    exit_code: 1,
    duration_ms: 812,
    surfaces: [],
    created_at: "2026-12-21T10:06:30+00:00",
  },
];

const INJECTED = "<img src=x onerror=alert(1)>";
const VERDICTS: Verdict[] = [
  {
    id: 81,
    run_id: RAT.run.id,
    checkpoint_id: null,
    spawn_id: 2,
    review_mode: "build_diff",
    artifact_version_id: null,
    git_head_sha: null,
    diff_sha: null,
    decision: "BLOCKED",
    findings: [
      {
        id: 811,
        code: "F-guard-missing",
        severity: "blocker",
        root_domain: "code",
        anchor_path: "web/src/lib/export.ts",
        anchor_quote: INJECTED,
        summary: "The export loop has no page bound.",
        status: "raised",
      },
    ],
    created_at: "2026-12-21T10:08:30+00:00",
  },
];

const PLAN_V1: Artifact = {
  ...(RAT.artifacts[0] as Artifact),
  id: 903,
  kind: "plan",
  name: "plan.md",
  version_no: 1,
};

/** The fixture run with a phase of its own, spawns, gates, verdicts and a single-version plan. */
function fullDetail(): RunDetail {
  return {
    ...RAT,
    run: { ...RAT.run, phase: "Build_Review (cold)" },
    spawns: SPAWNS,
    gate_runs: GATES,
    verdicts: VERDICTS,
    artifacts: [...RAT.artifacts, PLAN_V1],
  };
}

const diffRoute: FakeRoute = {
  method: "GET",
  path: SPEC_DIFF_PATH,
  response: {
    body: {
      run_slug: SLUG,
      kind: "spec",
      name: "spec.md",
      from_version: 1,
      to_version: 2,
      unified_diff: UNIFIED_DIFF,
    },
  },
};

function runRoute(detail: RunDetail | (() => RunDetail)): FakeRoute {
  return {
    method: "GET",
    path: RUN_PATH,
    handler: () => ({ body: typeof detail === "function" ? detail() : detail }),
  };
}

function decideRoute(cp: Checkpoint, applied = true): FakeRoute {
  return {
    method: "POST",
    path: decidePath(cp.id),
    handler: (request) => ({
      body: {
        checkpoint: {
          ...cp,
          status: "resolved",
          decision_text: (request.body as { decision: string }).decision,
          decided_source: "web",
        },
        applied,
      },
    }),
  };
}

function calls(api: FakeApi): string[] {
  return api.requestLog.map((r) => `${r.method} ${r.path}`);
}
function count(api: FakeApi, call: string): number {
  return calls(api).filter((c) => c === call).length;
}
function decideBodies(api: FakeApi): unknown[] {
  return api.requestLog.filter((r) => r.path.endsWith("/decide")).map((r) => r.body);
}
async function click(element: HTMLElement) {
  await act(async () => {
    fireEvent.click(element);
  });
}
async function workspace(slug = SLUG): Promise<HTMLElement> {
  const region = await screen.findByRole("region", { name: `Run workspace for ${slug}` });
  await within(region).findByLabelText("Current phase");
  return region;
}

const GRILL = RAT.checkpoints[1]!;
const ROUTINE = RAT.checkpoints[2]!;

beforeEach(() => {
  tokenStore.clear();
});

describe("run workspace states (AC-25(iv))", () => {
  it("shows an empty state and polls nothing when no run is selected", () => {
    const api = installFakeApi([]);
    render(<RunWorkspace slug={null} onGrillRevise={vi.fn()} />);
    expect(screen.getByText("Select a run on the board to open its workspace.")).toBeTruthy();
    expect(api.requestLog).toEqual([]);
  });

  it("shows skeletons, then an error with Retry when the run read fails, and Retry reloads", async () => {
    let fail = true;
    const api = installFakeApi([
      {
        method: "GET",
        path: RUN_PATH,
        handler: () => (fail ? { status: 500, body: { error: "internal" } } : { body: RAT }),
      },
      diffRoute,
    ]);
    render(<RunWorkspace slug={SLUG} onGrillRevise={vi.fn()} />);
    expect(screen.getByRole("group", { name: "Loading the run" })).toBeTruthy();

    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toContain("Could not load the run.");
    expect(alert.textContent).toContain("The API hit an internal error.");
    fail = false;
    await click(within(alert).getByRole("button", { name: "Retry" }));
    expect((await workspace()).textContent).toContain(RAT.run.title);
    expect(screen.queryByRole("alert")).toBeNull();
    expect(count(api, `GET ${RUN_PATH}`)).toBe(2);
  });
});

describe("run workspace panels (AC-23(ii)-(iv))", () => {
  it("shows the phase verbatim, the ledger as returned with no sums, gate rows and findings as text", async () => {
    installFakeApi([runRoute(fullDetail()), diffRoute]);
    render(<RunWorkspace slug={SLUG} onGrillRevise={vi.fn()} />);
    const region = await workspace();

    expect(within(region).getByLabelText("Current phase").textContent).toBe("Build_Review (cold)");

    const ledger = within(region).getByRole("table", { name: "Spawn tokens" });
    const rows = within(ledger).getAllByRole("row").slice(1);
    expect(rows).toHaveLength(SPAWNS.length);
    const cellTexts = (row: HTMLElement) =>
      within(row)
        .getAllByRole("cell")
        .map((c) => c.textContent);
    expect(cellTexts(rows[0]!)).toEqual([
      "architect", "model-strong", "model-strong", "n/a", "1", "no", "complete",
      "7", "1200", "300", "4500", "650", "40",
    ]);
    expect(cellTexts(rows[1]!)).toEqual([
      "critic", "model-strong", "model-fallback", "quota", "2", "yes", "complete",
      "11", "2100", "120", "9800", "870", "25",
    ]);
    // A spawn still running has null counters: shown as n/a, never as 0.
    expect(cellTexts(rows[2]!).slice(7)).toEqual(["n/a", "n/a", "n/a", "n/a", "n/a", "n/a"]);

    const value = (s: Spawn, k: (typeof COUNTERS)[number]) => s[k] ?? 0;
    const sums = new Set<string>();
    for (const k of COUNTERS) {
      sums.add(String(SPAWNS.reduce((acc, s) => acc + value(s, k), 0)));
    }
    for (const s of SPAWNS.slice(0, 2)) {
      sums.add(String(COUNTERS.reduce((acc, k) => acc + value(s, k), 0)));
      sums.add(String(COUNTERS.slice(1).reduce((acc, k) => acc + value(s, k), 0)));
    }
    sums.add(String(SPAWNS.reduce((acc, s) => acc + COUNTERS.reduce((a, k) => a + value(s, k), 0), 0)));
    const allCells = within(ledger)
      .getAllByRole("cell")
      .map((c) => c.textContent ?? "");
    expect(allCells.filter((t) => sums.has(t))).toEqual([]);
    expect(within(ledger).queryByText(/total/i)).toBeNull();

    const gates = within(region).getByRole("table", { name: "Gate runs" });
    const gateRows = within(gates).getAllByRole("row").slice(1).map(cellTexts);
    expect(gateRows).toEqual([
      ["web-suite", "local", "0", "51234", GATES[0]!.head_sha, "S1, S3"],
      ["tree-clean", "ci", "1", "812", GATES[1]!.head_sha, ""],
    ]);

    const verdict = within(region).getByRole("listitem", { name: "Verdict 81" });
    for (const text of [
      "BLOCKED",
      "build_diff",
      "blocker",
      "F-guard-missing",
      "web/src/lib/export.ts",
      "The export loop has no page bound.",
    ]) {
      expect(within(verdict).getByText(text)).toBeTruthy();
    }
    expect(within(verdict).getByText(INJECTED).tagName).toBe("BLOCKQUOTE");
    expect(region.querySelector("img")).toBeNull();
  });

  it("lists the merged timeline in time order with no phase events", async () => {
    installFakeApi([runRoute(fullDetail()), diffRoute]);
    render(<RunWorkspace slug={SLUG} onGrillRevise={vi.fn()} />);
    const region = await workspace();
    const events = within(within(region).getByRole("list", { name: "Events" }))
      .getAllByRole("listitem")
      .map((li) => li.querySelector("span")?.textContent);
    expect(events).toEqual([
      "architect spawn started",
      "architect spawn ended",
      "grill checkpoint raised",
      "grill checkpoint raised",
      "grill checkpoint resolved",
      "Gate web-suite exited 0",
      "Gate tree-clean exited 1",
      "critic spawn started",
      "critic spawn ended",
      "Verdict BLOCKED",
      "routine checkpoint raised",
      "mage spawn started",
    ]);
  });
});

describe("artifacts and steering (AC-13)", () => {
  it("requests the v1 to v2 diff by default and styles added and removed lines", async () => {
    const api = installFakeApi([runRoute(fullDetail()), diffRoute]);
    render(<RunWorkspace slug={SLUG} onGrillRevise={vi.fn()} />);
    const region = await workspace();

    const diff = await within(region).findByLabelText("Diff v1 to v2");
    expect(calls(api)).toContain(`GET ${SPEC_DIFF_PATH}`);
    const added = diff.querySelectorAll('[data-diff="added"]');
    const removed = diff.querySelectorAll('[data-diff="removed"]');
    expect([...added].map((l) => l.textContent)).toEqual(["+A 50k-row export completes in pages of 5k."]);
    expect([...removed].map((l) => l.textContent)).toEqual(["-A 50k-row export completes in pages."]);
    expect(added[0]!.className).toContain("text-ok");
    expect(removed[0]!.className).toContain("text-danger");
    // The file headers are not styled as changes.
    expect(diff.querySelectorAll('[data-diff="header"]')).toHaveLength(2);

    // A single-version artifact has no diff.
    await act(async () => {
      fireEvent.change(within(region).getByLabelText("Artifact"), { target: { value: "plan/plan.md" } });
    });
    expect(within(region).getByText("One version, so there is no diff.")).toBeTruthy();
    expect(calls(api).filter((c) => c.includes("/diff?"))).toEqual([`GET ${SPEC_DIFF_PATH}`]);
  });

  it("styles header lines only before the first hunk, and changes inside hunks by first character", () => {
    expect(
      classifyDiffLines([
        "--- spec.md v1",
        "+++ spec.md v2",
        "@@ -4,3 +4,3 @@",
        "----",
        "+++ plus marks kept",
        " context",
        "\\ No newline at end of file",
      ]),
    ).toEqual(["header", "header", "hunk", "removed", "added", "context", "context"]);
  });

  it("stops on a diff the API refuses with a 4xx and retries only when asked", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      let refuse = true;
      const api = installFakeApi([
        runRoute(RAT),
        {
          method: "GET",
          path: SPEC_DIFF_PATH,
          handler: () =>
            refuse
              ? { status: 422, body: { error: "invalid_request", fields: [] } }
              : diffRoute.response!,
        },
      ]);
      render(<RunWorkspace slug={SLUG} onGrillRevise={vi.fn()} />);
      const region = await workspace();
      const alert = await within(region).findByText(/Could not load the diff\./);
      expect(alert.textContent).toContain("The API refused the request as invalid.");

      // Well past the 60 s backoff cap: a refusal is not retried by itself.
      await act(async () => {
        vi.advanceTimersByTime(130000);
      });
      expect(count(api, `GET ${SPEC_DIFF_PATH}`)).toBe(1);

      refuse = false;
      await click(within(region).getByRole("button", { name: "Retry" }));
      expect(await within(region).findByLabelText("Diff v1 to v2")).toBeTruthy();
      expect(count(api, `GET ${SPEC_DIFF_PATH}`)).toBe(2);
    } finally {
      vi.useRealTimers();
    }
  });

  it("waits for a token after a 401 on the diff, then reloads once when one is saved", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    let clears = 0;
    const unsubscribe = tokenStore.subscribe((token) => {
      if (token === null) {
        clears += 1;
      }
    });
    try {
      const api = installFakeApi([
        runRoute(RAT),
        {
          method: "GET",
          path: SPEC_DIFF_PATH,
          handler: (request) =>
            request.headers.authorization === undefined
              ? { status: 401, body: { error: "unauthorized" } }
              : diffRoute.response!,
        },
      ]);
      render(<RunWorkspace slug={SLUG} onGrillRevise={vi.fn()} />);
      const region = await workspace();
      expect((await within(region).findByRole("status")).textContent).toBe(
        "Waiting for a bearer token to load the diff.",
      );
      await act(async () => {
        vi.advanceTimersByTime(130000);
      });
      expect(count(api, `GET ${SPEC_DIFF_PATH}`)).toBe(1);
      expect(clears).toBe(1);

      act(() => {
        tokenStore.set("test-bearer-token");
      });
      expect(await within(region).findByLabelText("Diff v1 to v2")).toBeTruthy();
      expect(count(api, `GET ${SPEC_DIFF_PATH}`)).toBe(2);
      expect(within(region).queryByText(/Waiting for a bearer token/)).toBeNull();
    } finally {
      unsubscribe();
      vi.useRealTimers();
    }
  });

  it("stops on a content read the API refuses with a 404 and retries only when asked", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      let refuse = true;
      const api = installFakeApi([
        runRoute(RAT),
        diffRoute,
        {
          method: "GET",
          path: SPEC_V2_PATH,
          handler: () => (refuse ? { status: 404, body: { error: "not_found" } } : { body: artifactV2 }),
        },
      ]);
      render(<RunWorkspace slug={SLUG} onGrillRevise={vi.fn()} />);
      const region = await workspace();
      await click(within(region).getByRole("button", { name: "View v2" }));
      const alert = await within(region).findByText(/Could not load the artifact\./);
      expect(alert.textContent).toContain("That item no longer exists.");

      await act(async () => {
        vi.advanceTimersByTime(130000);
      });
      expect(count(api, `GET ${SPEC_V2_PATH}`)).toBe(1);

      refuse = false;
      await click(within(region).getByRole("button", { name: "Retry" }));
      const content = await within(region).findByRole("region", { name: "spec.md v2" });
      expect(await within(content).findByRole("heading", { name: "Scope" })).toBeTruthy();
      expect(count(api, `GET ${SPEC_V2_PATH}`)).toBe(2);
    } finally {
      vi.useRealTimers();
    }
  });

  it("keeps retrying a diff that failed with a 5xx", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      const api = installFakeApi([
        runRoute(RAT),
        { method: "GET", path: SPEC_DIFF_PATH, response: { status: 500, body: { error: "internal" } } },
      ]);
      render(<RunWorkspace slug={SLUG} onGrillRevise={vi.fn()} />);
      const region = await workspace();
      await within(region).findByText(/Could not load the diff\./);
      await act(async () => {
        vi.advanceTimersByTime(130000);
      });
      expect(count(api, `GET ${SPEC_DIFF_PATH}`)).toBeGreaterThan(1);
    } finally {
      vi.useRealTimers();
    }
  });

  it("defaults to the two highest versions and asks for the pair the operator picks", async () => {
    const versions = [1, 2, 3].map((n) => ({
      ...(RAT.artifacts[0] as Artifact),
      id: 950 + n,
      version_no: n,
    }));
    // Listed out of order on purpose.
    const detail = { ...RAT, checkpoints: [], artifacts: [versions[2]!, versions[0]!, versions[1]!] };
    const diffPath = (from: number, to: number) =>
      `/v1/runs/${SLUG}/artifacts/spec/spec.md/diff?from_version=${from}&to_version=${to}`;
    const diffFor = (from: number, to: number): FakeRoute => ({
      method: "GET",
      path: diffPath(from, to),
      response: {
        body: { run_slug: SLUG, kind: "spec", name: "spec.md", from_version: from, to_version: to, unified_diff: "" },
      },
    });
    const api = installFakeApi([runRoute(detail), diffFor(2, 3), diffFor(1, 3)]);
    render(<RunWorkspace slug={SLUG} onGrillRevise={vi.fn()} />);
    const region = await workspace();
    expect(await within(region).findByText("No differences")).toBeTruthy();
    expect(calls(api).filter((c) => c.includes("/diff?"))).toEqual([`GET ${diffPath(2, 3)}`]);

    await act(async () => {
      fireEvent.change(within(region).getByLabelText("From"), { target: { value: "1" } });
    });
    await waitFor(() => expect(calls(api)).toContain(`GET ${diffPath(1, 3)}`));
  });

  it("shows a version's content on demand, as Markdown for a spec", async () => {
    const api = installFakeApi([
      runRoute(fullDetail()),
      diffRoute,
      { method: "GET", path: SPEC_V2_PATH, response: { body: artifactV2 } },
    ]);
    render(<RunWorkspace slug={SLUG} onGrillRevise={vi.fn()} />);
    const region = await workspace();
    expect(calls(api)).not.toContain(`GET ${SPEC_V2_PATH}`);

    await click(within(region).getByRole("button", { name: "View v2" }));
    const content = await within(region).findByRole("region", { name: "spec.md v2" });
    expect(await within(content).findByRole("heading", { name: "Scope" })).toBeTruthy();
    expect(content.querySelector("img")).toBeNull();
  });

  it("appends the returned command.body_text to Sent this session, kept per run across switches", async () => {
    const other = { ...RAT, run: { ...RAT.run, id: 58, slug: "atlas-other" }, checkpoints: [], artifacts: [] };
    const api = installFakeApi([
      runRoute(RAT),
      diffRoute,
      { method: "GET", path: "/v1/runs/atlas-other", response: { body: other } },
      {
        method: "POST",
        path: MESSAGES_PATH,
        handler: (request) => ({
          body: {
            command: {
              id: 501,
              run_id: RAT.run.id,
              source: "web",
              kind: "message",
              actor: "web",
              body_text: `stored: ${(request.body as { message: string }).message}`,
              processed_at: null,
              created_at: "2026-12-21T10:12:00+00:00",
            },
          },
        }),
      },
    ]);
    const { rerender } = render(<RunWorkspace slug={SLUG} onGrillRevise={vi.fn()} />);
    const region = await workspace();
    expect(within(region).getByText("Nothing sent from this tab yet.")).toBeTruthy();
    const send = within(region).getByRole("button", { name: "Send" }) as HTMLButtonElement;
    expect(send.disabled).toBe(true);

    fireEvent.change(within(region).getByLabelText("Message to the run"), {
      target: { value: "Hold the push until the gate is green." },
    });
    await click(send);
    const sent = await within(region).findByRole("list", { name: "Sent this session" });
    expect(within(sent).getAllByRole("listitem").map((li) => li.textContent)).toEqual([
      "stored: Hold the push until the gate is green.",
    ]);
    expect(api.requestLog.filter((r) => r.path === MESSAGES_PATH).map((r) => r.body)).toEqual([
      { message: "Hold the push until the gate is green." },
    ]);
    expect((within(region).getByLabelText("Message to the run") as HTMLTextAreaElement).value).toBe("");

    rerender(<RunWorkspace slug="atlas-other" onGrillRevise={vi.fn()} />);
    const otherRegion = await workspace("atlas-other");
    expect(within(otherRegion).getByText("Nothing sent from this tab yet.")).toBeTruthy();

    rerender(<RunWorkspace slug={SLUG} onGrillRevise={vi.fn()} />);
    const back = await workspace();
    expect(within(within(back).getByRole("list", { name: "Sent this session" })).getAllByRole("listitem")).toHaveLength(1);
  });
});

describe("steering drafts", () => {
  it("keeps text typed while a send is in flight, and keeps the draft when a send fails", async () => {
    let release: (r: Response) => void = () => undefined;
    let fail = false;
    installFakeApi([
      runRoute(RAT),
      diffRoute,
      {
        method: "POST",
        path: MESSAGES_PATH,
        raw: (request) => {
          if (fail) {
            return new Response(JSON.stringify({ error: "wrong_phase" }), {
              status: 409,
              headers: { "content-type": "application/json" },
            });
          }
          const message = (request.body as { message: string }).message;
          return new Promise<Response>((resolve) => {
            release = resolve;
          }).then(
            () =>
              new Response(
                JSON.stringify({
                  command: {
                    id: 601,
                    run_id: RAT.run.id,
                    source: "web",
                    kind: "message",
                    actor: "web",
                    body_text: message,
                    processed_at: null,
                    created_at: "2026-12-21T10:12:00+00:00",
                  },
                }),
                { status: 200, headers: { "content-type": "application/json" } },
              ),
          );
        },
      },
    ]);
    render(<RunWorkspace slug={SLUG} onGrillRevise={vi.fn()} />);
    const region = await workspace();
    const box = within(region).getByLabelText("Message to the run") as HTMLTextAreaElement;

    fireEvent.change(box, { target: { value: "First message" } });
    await click(within(region).getByRole("button", { name: "Send" }));
    fireEvent.change(box, { target: { value: "Second, still typing" } });
    await act(async () => {
      release(new Response(null));
    });
    const sent = await within(region).findByRole("list", { name: "Sent this session" });
    expect(within(sent).getAllByRole("listitem").map((li) => li.textContent)).toEqual(["First message"]);
    expect(box.value).toBe("Second, still typing");

    fail = true;
    await click(within(region).getByRole("button", { name: "Send" }));
    expect((await within(region).findByRole("alert")).textContent).toContain("Could not send the message.");
    expect(box.value).toBe("Second, still typing");
  });
});

describe("checkpoints in the workspace (AC-26)", () => {
  function grillRoutes(applied = true): FakeRoute[] {
    return [
      runRoute(RAT),
      diffRoute,
      { method: "GET", path: SPEC_V2_PATH, response: { body: artifactV2 } },
      decideRoute(GRILL, applied),
      decideRoute(ROUTINE),
    ];
  }

  it("offers Review spec for an open grill and inline options for the routine checkpoint", async () => {
    const api = installFakeApi(grillRoutes());
    render(<RunWorkspace slug={SLUG} onGrillRevise={vi.fn()} />);
    const region = await workspace();

    const grill = within(region).getByRole("listitem", { name: "grill checkpoint 2" });
    expect(within(grill).getByRole("button", { name: "Review spec" })).toBeTruthy();
    expect(within(grill).queryByRole("group", { name: "Decision" })).toBeNull();
    expect(within(grill).queryByRole("button", { name: /approve|ratify/i })).toBeNull();

    const routine = within(region).getByRole("listitem", { name: "routine checkpoint 3" });
    const group = within(routine).getByRole("group", { name: "Decision" });
    expect(within(group).getAllByRole("button").map((b) => b.textContent)).toEqual(["Continue"]);

    // The resolved grill shows its decision and source, and no controls.
    const resolved = within(region).getByRole("listitem", { name: "grill checkpoint 1" });
    expect(within(resolved).getByText("revise")).toBeTruthy();
    expect(within(resolved).getByText("web")).toBeTruthy();
    expect(within(resolved).queryByRole("button")).toBeNull();

    await click(within(grill).getByRole("button", { name: "Review spec" }));
    const review = await within(region).findByRole("region", { name: `Spec review for ${SLUG}` });
    await within(review).findByRole("heading", { name: "Written spec v2" });
    expect(within(review).getByText(/A 50k-row export completes in pages of 5k\./)).toBeTruthy();
    const labels = within(within(review).getByRole("group", { name: "Decision" }))
      .getAllByRole("button")
      .map((b) => b.textContent);
    expect(labels).toEqual(["Ratify Spec & Start Build", "Request Edits"]);
    expect(calls(api)).toContain(`GET ${SPEC_V2_PATH}`);
    // The workspace hands its run detail over, so the review does not read the run again.
    expect(count(api, `GET ${RUN_PATH}`)).toBe(1);
    expect(decideBodies(api)).toEqual([]);
  });

  it("sends one revise and calls onGrillRevise with the slug after Request Edits", async () => {
    const onGrillRevise = vi.fn();
    const api = installFakeApi(grillRoutes());
    render(<RunWorkspace slug={SLUG} onGrillRevise={onGrillRevise} />);
    const region = await workspace();
    await click(within(region).getByRole("button", { name: "Review spec" }));
    const review = await within(region).findByRole("region", { name: `Spec review for ${SLUG}` });
    await click(await within(review).findByRole("button", { name: "Request Edits" }));

    await waitFor(() => expect(onGrillRevise).toHaveBeenCalledTimes(1));
    expect(onGrillRevise).toHaveBeenCalledWith(SLUG);
    expect(decideBodies(api)).toEqual([{ decision: "revise" }]);
    expect(api.requestLog.find((r) => r.path === decidePath(GRILL.id))?.method).toBe("POST");
    expect(within(region).queryByRole("region", { name: `Spec review for ${SLUG}` })).toBeNull();
  });

  it("does not call onGrillRevise when Request Edits was not applied", async () => {
    const onGrillRevise = vi.fn();
    const api = installFakeApi(grillRoutes(false));
    render(<RunWorkspace slug={SLUG} onGrillRevise={onGrillRevise} />);
    const region = await workspace();
    await click(within(region).getByRole("button", { name: "Review spec" }));
    const review = await within(region).findByRole("region", { name: `Spec review for ${SLUG}` });
    await click(await within(review).findByRole("button", { name: "Request Edits" }));

    expect(await within(review).findByText("Already decided")).toBeTruthy();
    expect(decideBodies(api)).toEqual([{ decision: "revise" }]);
    expect(onGrillRevise).not.toHaveBeenCalled();
  });

  it("decides a revise on a non-grill checkpoint inline, reloads the run and never calls onGrillRevise", async () => {
    const onGrillRevise = vi.fn();
    const fork: Checkpoint = {
      ...ROUTINE,
      id: 304,
      seq_no: 4,
      kind: "genuine_fork",
      question: "Which way?",
      options: [
        { ordinal: 1, option_key: "keep", label: "Keep going" },
        { ordinal: 2, option_key: "revise", label: "Send it back" },
      ],
    };
    const api = installFakeApi([
      runRoute({ ...RAT, checkpoints: [fork] }),
      diffRoute,
      decideRoute(fork),
    ]);
    render(<RunWorkspace slug={SLUG} onGrillRevise={onGrillRevise} />);
    const region = await workspace();
    await click(within(region).getByRole("button", { name: "Send it back" }));

    await waitFor(() => expect(count(api, `GET ${RUN_PATH}`)).toBe(2));
    expect(decideBodies(api)).toEqual([{ decision: "revise" }]);
    expect(onGrillRevise).not.toHaveBeenCalled();
  });
  it("keeps an open review, a draft and the loaded diff through a second run load", async () => {
    const api = installFakeApi(grillRoutes());
    render(<RunWorkspace slug={SLUG} onGrillRevise={vi.fn()} />);
    const region = await workspace();
    await within(region).findByLabelText("Diff v1 to v2");
    await click(within(region).getByRole("button", { name: "Review spec" }));
    const review = await within(region).findByRole("region", { name: `Spec review for ${SLUG}` });
    await within(review).findByRole("heading", { name: "Written spec v2" });
    fireEvent.change(within(region).getByLabelText("Message to the run"), {
      target: { value: "Draft in progress" },
    });

    // A saved bearer makes the run poll load at once.
    act(() => {
      tokenStore.set("test-bearer-token");
    });
    await waitFor(() => expect(count(api, `GET ${RUN_PATH}`)).toBe(2));
    expect(count(api, `GET ${SPEC_DIFF_PATH}`)).toBe(1);
    expect(within(region).getByRole("heading", { name: "Written spec v2" })).toBeTruthy();
    expect((within(region).getByLabelText("Message to the run") as HTMLTextAreaElement).value).toBe(
      "Draft in progress",
    );
    expect(decideBodies(api)).toEqual([]);
  });
});

describe("Zone 3 in the console", () => {
  it("docks the workspace for the run picked on the board and marks its card", async () => {
    const running: Run = { ...RAT.run, status: "running", phase: "build" };
    const api = installFakeApi([
      { method: "GET", path: "/v1/ops/telemetry", response: { body: telemetry } },
      { method: "GET", path: "/v1/projects", response: { body: projects } },
      { method: "GET", path: BOARD_RUNS_PATHS.running!, response: { body: { runs: [running] } } },
      runRoute({ ...RAT, run: running }),
      diffRoute,
      ...emptyZone2Routes(),
    ]);
    render(<Console voiceAgentId={null} />);
    expect(screen.getByText("Select a run on the board to open its workspace.")).toBeTruthy();
    expect(calls(api)).not.toContain(`GET ${RUN_PATH}`);

    const card = await screen.findByRole("listitem", { name: `Run ${SLUG}` });
    const select = within(card).getByRole("button", { pressed: false });
    await click(select);

    const region = await workspace();
    expect(within(region).getByLabelText("Current phase").textContent).toBe("build");
    expect(within(card).getByRole("button", { pressed: true })).toBeTruthy();
    expect(card.className).toContain("border-accent");
    expect(count(api, `GET ${RUN_PATH}`)).toBe(1);
  });

  it("reopens the interview drawer after Request Edits on the workspace's grill review", async () => {
    let revised = false;
    const decisions = [
      { key: "outcome", value: "Exports stay under the gateway timeout." },
      { key: "scope", value: "The export endpoint only." },
    ];
    const interviewDetail: RunDetail = {
      ...RAT,
      run: { ...RAT.run, phase: "interview" },
      checkpoints: [RAT.checkpoints[0]!, { ...GRILL, status: "resolved", decision_text: "revise" }],
      decisions,
    };
    const api = installFakeApi([
      { method: "GET", path: "/v1/ops/telemetry", response: { body: telemetry } },
      { method: "GET", path: "/v1/projects", response: { body: projects } },
      { method: "GET", path: BOARD_RUNS_PATHS.awaiting_human!, response: { body: { runs: [RAT.run] } } },
      runRoute(() => (revised ? interviewDetail : RAT)),
      diffRoute,
      { method: "GET", path: SPEC_V2_PATH, response: { body: artifactV2 } },
      {
        method: "POST",
        path: decidePath(GRILL.id),
        handler: (request) => {
          revised = true;
          return {
            body: {
              checkpoint: {
                ...GRILL,
                status: "resolved",
                decision_text: (request.body as { decision: string }).decision,
              },
              applied: true,
            },
          };
        },
      },
      ...emptyZone2Routes(),
    ]);
    render(<Console voiceAgentId={null} />);
    const card = await screen.findByRole("listitem", { name: `Run ${SLUG}` });
    await click(within(card).getByRole("button", { pressed: false }));
    const region = await workspace();
    expect(screen.queryByRole("dialog")).toBeNull();

    await click(within(region).getByRole("button", { name: "Review spec" }));
    const review = await within(region).findByRole("region", { name: `Spec review for ${SLUG}` });
    await click(await within(review).findByRole("button", { name: "Request Edits" }));

    const dialog = await screen.findByRole("dialog", { name: "New Build Interview" });
    const outcome = (await within(dialog).findByLabelText("Outcome")) as HTMLTextAreaElement;
    expect(outcome.value).toBe(decisions[0]!.value);
    expect(decideBodies(api)).toEqual([{ decision: "revise" }]);
    expect(calls(api)).not.toContain("POST /v1/interviews");
  });
});

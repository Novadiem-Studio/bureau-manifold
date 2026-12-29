import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { installFakeApi, type FakeApi, type FakeRoute } from "../../../../tests/fakeApi";
import artifactV2 from "../../../../tests/fixtures/artifact-spec-v2.json";
import projects from "../../../../tests/fixtures/projects.json";
import runRatification from "../../../../tests/fixtures/run-ratification.json";
import runsFixture from "../../../../tests/fixtures/runs.json";
import telemetry from "../../../../tests/fixtures/telemetry.json";
import { emptyZone2Routes, INBOX_RUNS_PATH } from "../../../../tests/zone2Routes";
import type { Checkpoint, CheckpointKind, CheckpointOption, Run } from "../../../lib/api/types";
import { tokenStore } from "../../../lib/auth/token";
import { sortInboxRows, type InboxRow } from "../../../lib/inbox";
import { Console } from "../../Console";
import { CheckpointInbox } from "../CheckpointInbox";

const BASE_RUN = runsFixture.runs[0] as unknown as Run;
// Every open checkpoint the API knows about: more than the inbox loads, so N and M differ.
const OPEN_TOTAL = 40;
const telemetryRoute: FakeRoute = {
  method: "GET",
  path: "/v1/ops/telemetry",
  response: { body: { ...telemetry, queue: { ...telemetry.queue, open_checkpoints: OPEN_TOTAL } } },
};
const projectsRoute: FakeRoute = { method: "GET", path: "/v1/projects", response: { body: projects } };

function makeRun(id: number, slug: string, over: Partial<Run> = {}): Run {
  return {
    ...BASE_RUN,
    id,
    slug,
    title: `Title of ${slug}`,
    status: "awaiting_human",
    phase: "build",
    ...over,
  };
}

function makeCheckpoint(
  id: number,
  run: Run,
  kind: CheckpointKind,
  options: CheckpointOption[],
  raisedAt = "2026-12-21T10:00:00+00:00",
): Checkpoint {
  return {
    id,
    run_id: run.id,
    seq_no: 1,
    kind,
    status: "open",
    artifact_version_id: null,
    question: `Question ${id} (${kind})`,
    options,
    signals: [],
    decision_text: null,
    decided_source: null,
    raised_at: raisedAt,
    resolved_at: null,
  };
}

const opt = (ordinal: number, option_key: string, label: string): CheckpointOption => ({
  ordinal,
  option_key,
  label,
});

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json" },
  });
}

const checkpointsPath = (slug: string) => `/v1/runs/${slug}/checkpoints`;
const decidePath = (id: number) => `/v1/checkpoints/${id}/decide`;

function calls(api: FakeApi): string[] {
  return api.requestLog.map((r) => `${r.method} ${r.path}`);
}
function count(api: FakeApi, call: string): number {
  return calls(api).filter((c) => c === call).length;
}
function decideBodies(api: FakeApi): unknown[] {
  return api.requestLog
    .filter((r) => r.method === "POST" && /^\/v1\/checkpoints\/\d+\/decide$/.test(r.path))
    .map((r) => r.body);
}
function decideRoute(checkpoint: Checkpoint, applied = true, onDecide?: () => void): FakeRoute {
  return {
    method: "POST",
    path: decidePath(checkpoint.id),
    handler: (request) => {
      onDecide?.();
      const decision = (request.body as { decision: string }).decision;
      return {
        body: {
          checkpoint: { ...checkpoint, status: "resolved", decision_text: decision, decided_source: "web" },
          applied,
        },
      };
    },
  };
}
function buttonLabels(root: HTMLElement): string[] {
  const group = within(root).getByRole("group", { name: "Decision" });
  return within(group)
    .getAllByRole("button")
    .map((b) => b.textContent ?? "");
}
function row(kind: CheckpointKind, slug: string): HTMLElement {
  return screen.getByRole("listitem", { name: `${kind} checkpoint on ${slug}` });
}
async function click(element: HTMLElement) {
  await act(async () => {
    fireEvent.click(element);
  });
}

// One external_action, one grill and one genuine_fork, on three runs.
const pushRun = makeRun(1, "atlas-push");
const grillRun = makeRun(2, "atlas-grill", { phase: "spec_ratification" });
const forkRun = makeRun(3, "atlas-fork");
const pushCp = makeCheckpoint(11, pushRun, "external_action", [
  opt(2, "cancel", "Cancel the push"),
  opt(1, "approve", "Approve the push"),
]);
const grillCp = makeCheckpoint(12, grillRun, "grill", [
  opt(2, "revise", "Reopen the interview"),
  opt(1, "approve", "Approve the spec"),
]);
const forkCp = makeCheckpoint(13, forkRun, "genuine_fork", [
  opt(1, "left", "Take the left path"),
  opt(2, "right", "Take the right path"),
]);

function mixedRoutes(): FakeRoute[] {
  return [
    telemetryRoute,
    { method: "GET", path: INBOX_RUNS_PATH, response: { body: { runs: [forkRun, grillRun, pushRun] } } },
    { method: "GET", path: checkpointsPath(pushRun.slug), response: { body: { checkpoints: [pushCp] } } },
    { method: "GET", path: checkpointsPath(grillRun.slug), response: { body: { checkpoints: [grillCp] } } },
    { method: "GET", path: checkpointsPath(forkRun.slug), response: { body: { checkpoints: [forkCp] } } },
  ];
}

beforeEach(() => {
  tokenStore.clear();
});

describe("inbox order", () => {
  it("sorts external_action, grill, genuine_fork, then the rest, each oldest first", () => {
    const r = makeRun(9, "atlas-order");
    const rows: InboxRow[] = [
      ["routine", "2026-12-21T08:00:00+00:00"],
      ["genuine_fork", "2026-12-21T09:00:00+00:00"],
      ["grill", "2026-12-21T12:00:00+00:00"],
      ["design_model", "2026-12-21T07:00:00+00:00"],
      ["external_action", "2026-12-21T13:00:00+00:00"],
      // 08:00 UTC, earlier than grill#3's 12:00 UTC though its text sorts after: compared as time.
      ["grill", "2026-12-21T13:00:00+05:00"],
    ].map(([kind, at], i) => ({ run: r, checkpoint: makeCheckpoint(i + 1, r, kind as CheckpointKind, [], at) }));

    const sorted = sortInboxRows(rows).map((x) => `${x.checkpoint.kind}#${x.checkpoint.id}`);
    expect(sorted).toEqual([
      "external_action#5",
      "grill#6",
      "grill#3",
      "genuine_fork#2",
      "design_model#4",
      "routine#1",
    ]);
  });
});

describe("checkpoint inbox (AC-10, AC-25(iii))", () => {
  it("lists runs once and fans out to at most 25 checkpoint reads, 5 at a time", async () => {
    const runs = Array.from({ length: 30 }, (_, i) => makeRun(100 + i, `atlas-run-${i}`));
    let inFlight = 0;
    let maxInFlight = 0;
    const checkpointRoutes: FakeRoute[] = runs.map((run, i) => ({
      method: "GET",
      path: checkpointsPath(run.slug),
      raw: () => {
        inFlight += 1;
        maxInFlight = Math.max(maxInFlight, inFlight);
        const cp = makeCheckpoint(1000 + i, run, "routine", [opt(1, "continue", "Continue")]);
        return new Promise<Response>((resolve) => {
          setTimeout(() => {
            inFlight -= 1;
            resolve(jsonResponse({ checkpoints: [cp] }));
          }, 2);
        });
      },
    }));
    // The API is asked for 25, but answers with 30: the inbox still reads only 25 runs.
    const api = installFakeApi([
      telemetryRoute,
      { method: "GET", path: INBOX_RUNS_PATH, response: { body: { runs } } },
      ...checkpointRoutes,
    ]);
    render(<CheckpointInbox onGrillRevise={vi.fn()} />);

    expect(await screen.findByText(`25 shown of ${OPEN_TOTAL} open`)).toBeTruthy();
    expect(count(api, `GET ${INBOX_RUNS_PATH}`)).toBe(1);
    expect(calls(api).filter((c) => c.endsWith("/checkpoints"))).toHaveLength(25);
    expect(calls(api)).not.toContain(`GET ${checkpointsPath("atlas-run-25")}`);
    expect(maxInFlight).toBe(5);
    expect(calls(api).filter((c) => c.startsWith("GET /v1/runs?"))).toEqual([`GET ${INBOX_RUNS_PATH}`]);
  });

  it("shows the grill with Review spec only, and the other rows with their own options", async () => {
    const api = installFakeApi(mixedRoutes());
    render(<CheckpointInbox onGrillRevise={vi.fn()} />);
    await screen.findByText(`3 shown of ${OPEN_TOTAL} open`);

    const items = within(screen.getByRole("list", { name: "Open checkpoints" })).getAllByRole("listitem");
    expect(items.map((li) => li.getAttribute("aria-label"))).toEqual([
      "external_action checkpoint on atlas-push",
      "grill checkpoint on atlas-grill",
      "genuine_fork checkpoint on atlas-fork",
    ]);
    const grill = row("grill", "atlas-grill");
    expect(within(grill).getByText("Title of atlas-grill")).toBeTruthy();
    expect(within(grill).getByText(grillCp.question)).toBeTruthy();
    expect(within(grill).getByRole("button", { name: "Review spec" })).toBeTruthy();
    expect(within(grill).queryByRole("group", { name: "Decision" })).toBeNull();
    expect(within(grill).queryByRole("button", { name: /approve|ratify/i })).toBeNull();

    expect(buttonLabels(row("external_action", "atlas-push"))).toEqual([
      "Approve the push",
      "Cancel the push",
    ]);
    expect(buttonLabels(row("genuine_fork", "atlas-fork"))).toEqual([
      "Take the left path",
      "Take the right path",
    ]);
    expect(decideBodies(api)).toEqual([]);
  });

  it("sends one approve decide from an external_action row and refreshes", async () => {
    const api = installFakeApi([decideRoute(pushCp), ...mixedRoutes()]);
    render(<CheckpointInbox onGrillRevise={vi.fn()} />);
    await screen.findByText(`3 shown of ${OPEN_TOTAL} open`);

    await click(within(row("external_action", "atlas-push")).getByRole("button", { name: "Approve the push" }));
    await waitFor(() => expect(count(api, `GET ${INBOX_RUNS_PATH}`)).toBe(2));
    expect(decideBodies(api)).toEqual([{ decision: "approve" }]);
    expect(api.requestLog.find((r) => r.path === decidePath(pushCp.id))?.method).toBe("POST");
  });

  it("asks Confirm / Keep before a cancel decide: Keep sends nothing, Confirm sends cancel", async () => {
    const api = installFakeApi([decideRoute(pushCp), ...mixedRoutes()]);
    render(<CheckpointInbox onGrillRevise={vi.fn()} />);
    await screen.findByText(`3 shown of ${OPEN_TOTAL} open`);
    const push = row("external_action", "atlas-push");
    const confirmGroup = () => within(push).queryByRole("group", { name: "Cancel the push? This cannot be undone." });

    await click(within(push).getByRole("button", { name: "Cancel the push" }));
    expect(confirmGroup()).not.toBeNull();
    expect(document.activeElement?.textContent).toBe("Keep");
    expect(decideBodies(api)).toEqual([]);

    await click(within(confirmGroup()!).getByRole("button", { name: "Keep" }));
    expect(confirmGroup()).toBeNull();
    expect(decideBodies(api)).toEqual([]);
    // Mouse path: the trigger was never focused, and Keep still hands focus back to it.
    expect(document.activeElement).toBe(within(push).getByRole("button", { name: "Cancel the push" }));

    await click(within(push).getByRole("button", { name: "Cancel the push" }));
    await click(within(confirmGroup()!).getByRole("button", { name: "Confirm" }));
    // The options lock and the confirm step goes: focus rests on the Decision group, not the page.
    expect(document.activeElement).toBe(within(push).getByRole("group", { name: "Decision" }));
    await waitFor(() => expect(decideBodies(api)).toEqual([{ decision: "cancel" }]));
  });

  it("fills approve and marks cancel as danger by key, whatever the order", async () => {
    const reordered = makeCheckpoint(11, pushRun, "external_action", [
      opt(1, "cancel", "Cancel the push"),
      opt(2, "approve", "Approve the push"),
    ]);
    installFakeApi([
      telemetryRoute,
      { method: "GET", path: INBOX_RUNS_PATH, response: { body: { runs: [pushRun] } } },
      { method: "GET", path: checkpointsPath(pushRun.slug), response: { body: { checkpoints: [reordered] } } },
    ]);
    render(<CheckpointInbox onGrillRevise={vi.fn()} />);
    const push = await screen.findByRole("listitem", { name: "external_action checkpoint on atlas-push" });
    expect(buttonLabels(push)).toEqual(["Cancel the push", "Approve the push"]);
    const cancel = within(push).getByRole("button", { name: "Cancel the push" });
    const approve = within(push).getByRole("button", { name: "Approve the push" });
    expect(approve.className.split(" ")).toContain("bg-accent");
    expect(cancel.className.split(" ")).not.toContain("bg-accent");
    expect(cancel.className.split(" ")).toContain("text-danger");
    expect(approve.className.split(" ")).not.toContain("text-danger");
  });

  it("says Already decided when the decide was not applied, even after the row is gone", async () => {
    let decided = false;
    const api = installFakeApi([
      decideRoute(pushCp, false, () => {
        decided = true;
      }),
      telemetryRoute,
      {
        method: "GET",
        path: INBOX_RUNS_PATH,
        handler: () => ({ body: { runs: decided ? [] : [pushRun] } }),
      },
      { method: "GET", path: checkpointsPath(pushRun.slug), response: { body: { checkpoints: [pushCp] } } },
    ]);
    render(<CheckpointInbox onGrillRevise={vi.fn()} />);
    await screen.findByText(`1 shown of ${OPEN_TOTAL} open`);

    await click(within(row("external_action", "atlas-push")).getByRole("button", { name: "Approve the push" }));
    expect(await screen.findByText("No open checkpoints")).toBeTruthy();
    expect(screen.getByRole("status").textContent).toBe("Already decided elsewhere: atlas-push");
    expect(count(api, `GET ${INBOX_RUNS_PATH}`)).toBe(2);
    expect(decideBodies(api)).toEqual([{ decision: "approve" }]);

    // The next successful load clears it. A saved bearer makes the poll load at once.
    act(() => {
      tokenStore.set("test-bearer-token");
    });
    await waitFor(() => expect(count(api, `GET ${INBOX_RUNS_PATH}`)).toBe(3));
    await waitFor(() => expect(screen.queryByText(/Already decided elsewhere/)).toBeNull());
  });

  it("lets the operator dismiss the Already decided notice", async () => {
    installFakeApi([
      decideRoute(pushCp, false),
      telemetryRoute,
      { method: "GET", path: INBOX_RUNS_PATH, response: { body: { runs: [pushRun] } } },
      { method: "GET", path: checkpointsPath(pushRun.slug), response: { body: { checkpoints: [pushCp] } } },
    ]);
    render(<CheckpointInbox onGrillRevise={vi.fn()} />);
    await screen.findByText(`1 shown of ${OPEN_TOTAL} open`);
    await click(within(row("external_action", "atlas-push")).getByRole("button", { name: "Approve the push" }));
    await screen.findByText("Already decided elsewhere: atlas-push");

    await click(screen.getByRole("button", { name: "Dismiss" }));
    expect(screen.queryByText(/Already decided elsewhere/)).toBeNull();
  });

  it("offers Refresh on an inline 409 and reloads the inbox once", async () => {
    let decided = false;
    const replacement = { ...pushCp, id: 99, question: "Push again with the new head?" };
    const api = installFakeApi([
      {
        method: "POST",
        path: decidePath(pushCp.id),
        handler: () => {
          decided = true;
          return { status: 409, body: { error: "wrong_phase" } };
        },
      },
      telemetryRoute,
      { method: "GET", path: INBOX_RUNS_PATH, response: { body: { runs: [pushRun] } } },
      {
        method: "GET",
        path: checkpointsPath(pushRun.slug),
        handler: () => ({ body: { checkpoints: [decided ? replacement : pushCp] } }),
      },
    ]);
    render(<CheckpointInbox onGrillRevise={vi.fn()} />);
    await screen.findByText(pushCp.question);

    await click(within(row("external_action", "atlas-push")).getByRole("button", { name: "Approve the push" }));
    const refreshButton = await within(row("external_action", "atlas-push")).findByRole("button", {
      name: "Refresh",
    });
    expect(count(api, `GET ${INBOX_RUNS_PATH}`)).toBe(1);

    await click(refreshButton);
    expect(await screen.findByText(replacement.question)).toBeTruthy();
    expect(screen.queryByText(pushCp.question)).toBeNull();
    expect(count(api, `GET ${INBOX_RUNS_PATH}`)).toBe(2);
  });

  it("shows No open checkpoints for an empty fan-out, with M from telemetry", async () => {
    const api = installFakeApi([
      telemetryRoute,
      { method: "GET", path: INBOX_RUNS_PATH, response: { body: { runs: [] } } },
    ]);
    render(<CheckpointInbox onGrillRevise={vi.fn()} />);
    expect(await screen.findByText("No open checkpoints")).toBeTruthy();
    expect(screen.getByText(`0 shown of ${OPEN_TOTAL} open`)).toBeTruthy();
    expect(calls(api).filter((c) => c.endsWith("/checkpoints"))).toEqual([]);
  });

  it("shows skeleton rows while loading and an error state when the list fails", async () => {
    installFakeApi([
      telemetryRoute,
      { method: "GET", path: INBOX_RUNS_PATH, response: { status: 500, body: { error: "internal" } } },
    ]);
    render(<CheckpointInbox onGrillRevise={vi.fn()} />);
    expect(screen.getByRole("group", { name: "Loading checkpoints" })).toBeTruthy();
    expect((await screen.findByRole("alert")).textContent).toContain("Could not load the inbox.");
    expect(screen.getByRole("button", { name: "Retry inbox" })).toBeTruthy();
  });
});

// The open grill in run-ratification.json is checkpoint 302 on spec v2.
const RAT_SLUG = runRatification.run.slug;
const RAT_RUN = runRatification.run as unknown as Run;
const RAT_RUN_PATH = `/v1/runs/${RAT_SLUG}`;
const ARTIFACT_PATH = `/v1/runs/${RAT_SLUG}/artifacts/spec/spec.md?version_no=2`;
const artifactRoute: FakeRoute = { method: "GET", path: ARTIFACT_PATH, response: { body: artifactV2 } };
const openGrill = runRatification.checkpoints[1] as unknown as Checkpoint;

describe("options come from the API (AC-9)", () => {
  it("renders a grill's extra option in Review spec, and a row's extra option inline, by ordinal", async () => {
    const grillWithHold: Checkpoint = {
      ...openGrill,
      options: [
        opt(3, "revise", "Reopen the interview to revise the spec"),
        opt(1, "approve", "Approve spec and start the build"),
        opt(2, "hold", "Hold the spec for a later look"),
      ],
    };
    const detail = {
      ...runRatification,
      checkpoints: [runRatification.checkpoints[0], grillWithHold],
    };
    const pushWithHold = makeCheckpoint(21, pushRun, "external_action", [
      opt(3, "cancel", "Cancel the push"),
      opt(1, "approve", "Approve the push"),
      opt(2, "hold", "Hold the push"),
    ]);
    const api = installFakeApi([
      telemetryRoute,
      { method: "GET", path: INBOX_RUNS_PATH, response: { body: { runs: [RAT_RUN, pushRun] } } },
      { method: "GET", path: checkpointsPath(RAT_SLUG), response: { body: { checkpoints: [grillWithHold] } } },
      { method: "GET", path: checkpointsPath(pushRun.slug), response: { body: { checkpoints: [pushWithHold] } } },
      { method: "GET", path: RAT_RUN_PATH, response: { body: detail } },
      artifactRoute,
    ]);
    render(<CheckpointInbox onGrillRevise={vi.fn()} />);
    await screen.findByText(`2 shown of ${OPEN_TOTAL} open`);

    expect(buttonLabels(row("external_action", "atlas-push"))).toEqual([
      "Approve the push",
      "Hold the push",
      "Cancel the push",
    ]);

    await click(within(row("grill", RAT_SLUG)).getByRole("button", { name: "Review spec" }));
    const review = await screen.findByRole("region", { name: `Spec review for ${RAT_SLUG}` });
    await within(review).findByRole("heading", { name: "Written spec v2" });
    expect(buttonLabels(review)).toEqual([
      "Ratify Spec & Start Build",
      "Hold the spec for a later look",
      "Request Edits",
    ]);
    expect(decideBodies(api)).toEqual([]);
  });
});

describe("revise from the inbox (AC-31(ii))", () => {
  const interviewDecisions = [
    { key: "outcome", value: "Exports stay under the gateway timeout." },
    { key: "scope", value: "The export endpoint only." },
  ];

  it("reopens the drawer for that run after Request Edits on a grill, and only then", async () => {
    let revised = false;
    const interviewDetail = {
      ...runRatification,
      run: { ...runRatification.run, phase: "interview" },
      checkpoints: [{ ...openGrill, status: "resolved", decision_text: "revise" }],
      decisions: interviewDecisions,
    };
    const api = installFakeApi([
      telemetryRoute,
      projectsRoute,
      { method: "GET", path: INBOX_RUNS_PATH, response: { body: { runs: [RAT_RUN] } } },
      {
        method: "GET",
        path: checkpointsPath(RAT_SLUG),
        handler: () => ({ body: { checkpoints: revised ? [] : [openGrill] } }),
      },
      {
        method: "GET",
        path: RAT_RUN_PATH,
        handler: () => ({ body: revised ? interviewDetail : runRatification }),
      },
      artifactRoute,
      decideRoute(openGrill, true, () => {
        revised = true;
      }),
      ...emptyZone2Routes(),
    ]);
    render(<Console voiceAgentId={null} />);

    await click(await screen.findByRole("button", { name: "Review spec" }));
    const review = await screen.findByRole("region", { name: `Spec review for ${RAT_SLUG}` });
    await within(review).findByRole("heading", { name: "Written spec v2" });
    // Reviewing alone opens nothing.
    expect(screen.queryByRole("dialog")).toBeNull();
    const readsBeforeDecide = count(api, `GET ${RAT_RUN_PATH}`);

    await click(within(review).getByRole("button", { name: "Request Edits" }));
    const dialog = await screen.findByRole("dialog", { name: "New Build Interview" });
    const outcome = (await within(dialog).findByLabelText("Outcome")) as HTMLTextAreaElement;
    expect(outcome.value).toBe(interviewDecisions[0]!.value);
    expect((within(dialog).getByLabelText("Scope") as HTMLTextAreaElement).value).toBe(
      interviewDecisions[1]!.value,
    );
    // The drawer read the run itself, after the decide.
    expect(count(api, `GET ${RAT_RUN_PATH}`)).toBe(readsBeforeDecide + 1);
    expect(screen.queryByRole("region", { name: `Spec review for ${RAT_SLUG}` })).toBeNull();

    expect(decideBodies(api)).toEqual([{ decision: "revise" }]);
    expect(calls(api)).not.toContain("POST /v1/runs");
    expect(calls(api)).not.toContain("POST /v1/interviews");
  });

  it("keeps the drawer shut when Request Edits on a grill was not applied", async () => {
    const api = installFakeApi([
      telemetryRoute,
      projectsRoute,
      { method: "GET", path: INBOX_RUNS_PATH, response: { body: { runs: [RAT_RUN] } } },
      { method: "GET", path: checkpointsPath(RAT_SLUG), response: { body: { checkpoints: [openGrill] } } },
      { method: "GET", path: RAT_RUN_PATH, response: { body: runRatification } },
      artifactRoute,
      decideRoute(openGrill, false),
      ...emptyZone2Routes(),
    ]);
    render(<Console voiceAgentId={null} />);
    await click(await screen.findByRole("button", { name: "Review spec" }));
    const review = await screen.findByRole("region", { name: `Spec review for ${RAT_SLUG}` });
    await click(await within(review).findByRole("button", { name: "Request Edits" }));

    expect(await screen.findByText(`Already decided elsewhere: ${RAT_SLUG}`)).toBeTruthy();
    await waitFor(() => expect(count(api, `GET ${INBOX_RUNS_PATH}`)).toBe(2));
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(count(api, `GET ${RAT_RUN_PATH}`)).toBe(1);
    expect(decideBodies(api)).toEqual([{ decision: "revise" }]);
  });

  it("decides a revise on a design_model or genuine_fork row inline and never opens the drawer", async () => {
    const modelRun = makeRun(31, "atlas-model");
    const forkRun2 = makeRun(32, "atlas-fork-two");
    const modelCp = makeCheckpoint(41, modelRun, "design_model", [
      opt(1, "approve", "Accept the model"),
      opt(2, "revise", "Rework the model"),
    ]);
    const forkCp2 = makeCheckpoint(42, forkRun2, "genuine_fork", [
      opt(1, "keep", "Keep going"),
      opt(2, "revise", "Send it back"),
    ]);
    const api = installFakeApi([
      telemetryRoute,
      projectsRoute,
      { method: "GET", path: INBOX_RUNS_PATH, response: { body: { runs: [modelRun, forkRun2] } } },
      { method: "GET", path: checkpointsPath(modelRun.slug), response: { body: { checkpoints: [modelCp] } } },
      { method: "GET", path: checkpointsPath(forkRun2.slug), response: { body: { checkpoints: [forkCp2] } } },
      decideRoute(modelCp),
      decideRoute(forkCp2),
      ...emptyZone2Routes(),
    ]);
    render(<Console voiceAgentId={null} />);
    await screen.findByText(`2 shown of ${OPEN_TOTAL} open`);

    await click(within(row("design_model", modelRun.slug)).getByRole("button", { name: "Rework the model" }));
    await waitFor(() => expect(decideBodies(api)).toHaveLength(1));
    expect(screen.queryByRole("dialog")).toBeNull();

    await click(within(row("genuine_fork", forkRun2.slug)).getByRole("button", { name: "Send it back" }));
    await waitFor(() => expect(decideBodies(api)).toHaveLength(2));
    await waitFor(() => expect(count(api, `GET ${INBOX_RUNS_PATH}`)).toBe(3));
    expect(screen.queryByRole("dialog")).toBeNull();

    expect(decideBodies(api)).toEqual([{ decision: "revise" }, { decision: "revise" }]);
    expect(calls(api).filter((c) => /^GET \/v1\/runs\/[^/?]+$/.test(c))).toEqual([]);
    expect(calls(api)).not.toContain("POST /v1/runs");
  });
});

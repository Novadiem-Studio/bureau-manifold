import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { installFakeApi, type FakeApi, type FakeRoute } from "../../../../tests/fakeApi";
import projects from "../../../../tests/fixtures/projects.json";
import runRatification from "../../../../tests/fixtures/run-ratification.json";
import runsFixture from "../../../../tests/fixtures/runs.json";
import telemetry from "../../../../tests/fixtures/telemetry.json";
import {
  BOARD_RUNS_PATHS,
  emptyZone2Routes,
  emptyZone4Routes,
  INBOX_RUNS_PATH,
} from "../../../../tests/zone2Routes";
import type { Run } from "../../../lib/api/types";
import { tokenStore } from "../../../lib/auth/token";
import { Console } from "../../Console";
import { RunBoard } from "../RunBoard";

const BASE_RUN = runsFixture.runs[0] as unknown as Run;

function makeRun(id: number, slug: string, over: Partial<Run>): Run {
  return { ...BASE_RUN, id, slug, title: `Title of ${slug}`, ...over };
}

const queued = makeRun(1, "atlas-queued", { status: "queued", phase: "queued" });
const interviewing = makeRun(2, "atlas-interviewing", { status: "awaiting_human", phase: "interview" });
const ratifying = makeRun(3, "atlas-ratifying", { status: "awaiting_human", phase: "spec_ratification" });
const running = makeRun(4, "atlas-running", { status: "running", phase: "build" });
const paused = makeRun(5, "atlas-paused", { status: "paused", phase: "build" });
const complete = makeRun(6, "atlas-complete", { status: "complete", phase: "done", pr_number: 77 });
const queuedInterview = makeRun(7, "atlas-queued-interview", { status: "queued", phase: "interview" });

const telemetryRoute: FakeRoute = { method: "GET", path: "/v1/ops/telemetry", response: { body: telemetry } };
const projectsRoute: FakeRoute = { method: "GET", path: "/v1/projects", response: { body: projects } };

function listRoute(status: string, runs: Run[]): FakeRoute {
  return { method: "GET", path: BOARD_RUNS_PATHS[status]!, response: { body: { runs } } };
}

function boardRoutes(): FakeRoute[] {
  return [
    listRoute("queued", [queued, queuedInterview]),
    listRoute("awaiting_human", [interviewing, ratifying]),
    listRoute("running", [running]),
    listRoute("paused", [paused]),
    listRoute("complete", [complete]),
    listRoute("failed", []),
    listRoute("cancelled", []),
  ];
}

const RUN_PATH = `/v1/runs/${interviewing.slug}`;
const DECISIONS = [
  { key: "outcome", value: "Exports finish in pages." },
  { key: "scope", value: "Only the export worker." },
  { key: "non_goals", value: "No import changes." },
  { key: "risk_surfaces", value: "Customer data." },
  { key: "acceptance_criteria", value: "A 50k-row export completes." },
];
const interviewDetail = {
  ...runRatification,
  run: interviewing,
  checkpoints: [],
  artifacts: [],
  decisions: DECISIONS,
};
const SLOT_LABELS: Record<string, string> = {
  outcome: "Outcome",
  scope: "Scope",
  non_goals: "Non-goals",
  risk_surfaces: "Risk surfaces",
  acceptance_criteria: "Acceptance criteria",
};

function calls(api: FakeApi): string[] {
  return api.requestLog.map((r) => `${r.method} ${r.path}`);
}
function runReads(api: FakeApi): number {
  return calls(api).filter((c) => c === `GET ${RUN_PATH}`).length;
}
function hasBuildRequest(api: FakeApi): boolean {
  return api.requestLog.some(
    (r) =>
      (r.method === "POST" && r.path === "/v1/runs") ||
      (r.method === "POST" &&
        /\/decide$/.test(r.path) &&
        (r.body as { decision?: string } | null)?.decision === "approve"),
  );
}
function card(slug: string): HTMLElement {
  return screen.getByRole("listitem", { name: `Run ${slug}` });
}
function column(name: string): HTMLElement {
  return screen.getByRole("region", { name });
}
async function click(element: HTMLElement) {
  await act(async () => {
    fireEvent.click(element);
  });
}
function expectPrefilled(dialog: HTMLElement) {
  for (const { key, value } of DECISIONS) {
    expect((within(dialog).getByLabelText(SLOT_LABELS[key]!) as HTMLTextAreaElement).value).toBe(value);
  }
}

beforeEach(() => {
  tokenStore.clear();
});

describe("run board", () => {
  it("makes one list call per status and puts each run in its column", async () => {
    const api = installFakeApi([...boardRoutes()]);
    const onSelect = vi.fn();
    render(<RunBoard selectedSlug={null} onSelect={onSelect} onResumeInterview={vi.fn()} />);
    expect(screen.getByRole("group", { name: "Loading runs" })).toBeTruthy();
    await screen.findByText("atlas-queued");

    expect(calls(api).sort()).toEqual(Object.values(BOARD_RUNS_PATHS).map((p) => `GET ${p}`).sort());
    const slugsIn = (name: string) =>
      within(column(name))
        .queryAllByRole("listitem")
        .map((li) => li.getAttribute("aria-label"));
    expect(slugsIn("Queued / Interviewing")).toEqual([
      "Run atlas-queued",
      "Run atlas-queued-interview",
      "Run atlas-interviewing",
    ]);
    expect(slugsIn("Running")).toEqual(["Run atlas-running"]);
    expect(slugsIn("Awaiting Human / Complete")).toEqual([
      "Run atlas-ratifying",
      "Run atlas-paused",
      "Run atlas-complete",
    ]);
    expect(within(card("atlas-paused")).getByText("paused", { selector: "span" })).toBeTruthy();
    expect(within(card("atlas-complete")).getByText("#77")).toBeTruthy();
    expect(within(card("atlas-complete")).getByText(BASE_RUN.workflow)).toBeTruthy();
    expect(within(card("atlas-complete")).getByText("done")).toBeTruthy();
    expect(screen.queryByText(/showing/)).toBeNull();

    await click(within(card("atlas-running")).getByRole("button", { name: /atlas-running/ }));
    expect(onSelect).toHaveBeenCalledWith("atlas-running");
  });

  it("says showing N on a column whose list hit its limit", async () => {
    const many = Array.from({ length: 10 }, (_, i) =>
      makeRun(100 + i, `atlas-done-${i}`, { status: "complete", phase: "done" }),
    );
    installFakeApi([listRoute("complete", many), ...emptyZone2Routes()]);
    render(<RunBoard selectedSlug={null} onSelect={vi.fn()} onResumeInterview={vi.fn()} />);
    await screen.findByText("atlas-done-0");
    expect(within(column("Awaiting Human / Complete")).getByText("(showing 10)")).toBeTruthy();
    expect(within(column("Running")).queryByText(/showing/)).toBeNull();
  });

  it("shows an empty state and an error state", async () => {
    installFakeApi(emptyZone2Routes());
    const { unmount } = render(
      <RunBoard selectedSlug={null} onSelect={vi.fn()} onResumeInterview={vi.fn()} />,
    );
    expect(await screen.findByText("No runs yet")).toBeTruthy();
    unmount();

    installFakeApi([
      { method: "GET", path: BOARD_RUNS_PATHS.running!, response: { status: 500, body: { error: "internal" } } },
      ...emptyZone2Routes(),
    ]);
    render(<RunBoard selectedSlug={null} onSelect={vi.fn()} onResumeInterview={vi.fn()} />);
    expect((await screen.findByRole("alert")).textContent).toContain("Could not load the board.");
    expect(screen.getByRole("button", { name: "Retry board" })).toBeTruthy();
  });
});

describe("Resume interview from the board (AC-31(i))", () => {
  function consoleRoutes(): FakeRoute[] {
    return [
      telemetryRoute,
      projectsRoute,
      // The inbox stays empty here: this test is about the board.
      { method: "GET", path: INBOX_RUNS_PATH, response: { body: { runs: [] } } },
      ...boardRoutes(),
      { method: "GET", path: RUN_PATH, response: { body: interviewDetail } },
      ...emptyZone4Routes(),
    ];
  }

  it("offers Resume only on an awaiting-human interview card and opens the prefilled drawer", async () => {
    const api = installFakeApi(consoleRoutes());
    render(<Console voiceAgentId={null} />);
    await screen.findByText("atlas-interviewing");

    for (const run of [queued, queuedInterview, ratifying, running, paused, complete]) {
      expect(within(card(run.slug)).queryByRole("button", { name: "Resume interview" })).toBeNull();
    }
    expect(screen.getAllByRole("button", { name: "Resume interview" })).toHaveLength(1);
    expect(screen.queryByRole("dialog")).toBeNull();

    await click(within(card(interviewing.slug)).getByRole("button", { name: "Resume interview" }));
    const dialog = await screen.findByRole("dialog", { name: "New Build Interview" });
    await within(dialog).findByLabelText("Outcome");
    expectPrefilled(dialog);
    expect(runReads(api)).toBe(1);
    expect(hasBuildRequest(api)).toBe(false);
    expect(calls(api)).not.toContain("POST /v1/interviews");
  });

  it("resumes the same run again after Start a new interview and a close", async () => {
    const api = installFakeApi(consoleRoutes());
    render(<Console voiceAgentId={null} />);
    const resume = async () =>
      click(within(await screen.findByRole("listitem", { name: `Run ${interviewing.slug}` })).getByRole("button", {
        name: "Resume interview",
      }));

    await resume();
    const dialog = await screen.findByRole("dialog", { name: "New Build Interview" });
    await within(dialog).findByLabelText("Outcome");
    expect(runReads(api)).toBe(1);

    // The fresh path: a blank step 1, and the run is not read again.
    await click(within(dialog).getByRole("button", { name: "Start a new interview" }));
    expect(await within(dialog).findByRole("button", { name: "Start text interview" })).toBeTruthy();
    expect((within(dialog).getByLabelText("Slug") as HTMLInputElement).value).toBe("");
    expect(within(dialog).queryByLabelText("Outcome")).toBeNull();
    expect(runReads(api)).toBe(1);

    await click(within(dialog).getAllByRole("button", { name: "Close" })[0]!);
    expect(screen.queryByRole("dialog")).toBeNull();

    // Resuming the same slug reads the run again and shows its form, not the blank step 1.
    await resume();
    const reopened = await screen.findByRole("dialog", { name: "New Build Interview" });
    await within(reopened).findByLabelText("Outcome");
    expectPrefilled(reopened);
    expect(runReads(api)).toBe(2);
    expect(hasBuildRequest(api)).toBe(false);
  });

  it("keeps a half-typed new interview across a close: only resumes get a fresh drawer", async () => {
    installFakeApi(consoleRoutes());
    render(<Console voiceAgentId={null} />);
    const zone1 = screen.getByRole("region", { name: "Zone 1: Telemetry and dispatch" });
    const openNew = () => click(within(zone1).getByRole("button", { name: "New Build Interview" }));

    await openNew();
    const dialog = await screen.findByRole("dialog", { name: "New Build Interview" });
    fireEvent.change(await within(dialog).findByLabelText("Slug"), { target: { value: "atlas-half" } });
    await click(within(dialog).getAllByRole("button", { name: "Close" })[0]!);

    await openNew();
    const reopened = await screen.findByRole("dialog", { name: "New Build Interview" });
    await waitFor(() =>
      expect((within(reopened).getByLabelText("Slug") as HTMLInputElement).value).toBe("atlas-half"),
    );
  });
});

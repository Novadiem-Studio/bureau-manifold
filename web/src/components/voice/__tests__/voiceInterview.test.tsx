import { act, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import { installFakeApi, type FakeApi, type FakeRoute } from "../../../../tests/fakeApi";
import { emptyZone2Routes } from "../../../../tests/zone2Routes";
import artifactV2 from "../../../../tests/fixtures/artifact-spec-v2.json";
import startFixture from "../../../../tests/fixtures/interview-start.json";
import projects from "../../../../tests/fixtures/projects.json";
import runRatification from "../../../../tests/fixtures/run-ratification.json";
import telemetry from "../../../../tests/fixtures/telemetry.json";
import { tokenStore } from "../../../lib/auth/token";
import { ELEVENLABS_WIDGET_SRC, VOICE_POLL_DEADLINE_MS, VOICE_POLL_MS } from "../../../lib/config";
import { Console } from "../../Console";
import { loadWidget } from "../loadWidget";

// The real loader is never used here: no test appends the widget script or reaches any host.
vi.mock("../loadWidget", () => ({ loadWidget: vi.fn() }));
const loader = vi.mocked(loadWidget);

const AGENT_ID = "agent-acme-voice-01";
const BEARER = "test-bearer-token";
const SLUG = startFixture.run.slug;
const RUN_PATH = `/v1/runs/${SLUG}`;
// The open grill in run-ratification.json is checkpoint 302, pointing at spec v2.
const OPEN_GRILL_ID = 302;
const DECIDE_PATH = `/v1/checkpoints/${OPEN_GRILL_ID}/decide`;
const ARTIFACT_PATH = `/v1/runs/${SLUG}/artifacts/spec/spec.md?version_no=2`;
const VOICE_BUTTON = "Voice Interview (ElevenLabs)";
const OUTCOME = "Exports stay under the 30 s gateway timeout.";

// The run while the agent is still interviewing: one section captured so far, no checkpoint.
const interviewing = {
  ...runRatification,
  run: { ...runRatification.run, phase: "interview" },
  checkpoints: [],
  artifacts: [],
  decisions: [{ key: "outcome", value: OUTCOME }],
};

function deferred<T>() {
  let resolve!: (value: T) => void;
  let reject!: (reason: unknown) => void;
  const promise = new Promise<T>((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json" },
  });
}

const telemetryRoute: FakeRoute = {
  method: "GET",
  path: "/v1/ops/telemetry",
  response: { body: telemetry },
};
const projectsRoute: FakeRoute = { method: "GET", path: "/v1/projects", response: { body: projects } };
const startRoute: FakeRoute = {
  method: "POST",
  path: "/v1/interviews",
  response: { status: 201, body: startFixture },
};
const artifactRoute: FakeRoute = { method: "GET", path: ARTIFACT_PATH, response: { body: artifactV2 } };
const decideRoute: FakeRoute = {
  method: "POST",
  path: DECIDE_PATH,
  handler: (request) => ({
    body: {
      checkpoint: {
        ...runRatification.checkpoints[1],
        status: "resolved",
        decision_text: (request.body as { decision: string }).decision,
        decided_source: "web",
        resolved_at: "2026-12-21T10:10:00+00:00",
      },
      applied: true,
    },
  }),
};
// Answers each run read with the next detail in `replies`, repeating the last one.
function runRoute(...replies: unknown[]): FakeRoute {
  let reads = 0;
  return {
    method: "GET",
    path: RUN_PATH,
    handler: () => {
      const body = replies[Math.min(reads, replies.length - 1)];
      reads += 1;
      return { body };
    },
  };
}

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
      (r.method === "POST" && /^\/v1\/checkpoints\/[^/]+\/decide$/.test(r.path)),
  );
}
function widgetScripts(): HTMLScriptElement[] {
  return Array.from(document.querySelectorAll("script")).filter(
    (s) => s.getAttribute("src") === ELEVENLABS_WIDGET_SRC || s.src === ELEVENLABS_WIDGET_SRC,
  );
}
function widget(): Element | null {
  return document.querySelector("elevenlabs-convai");
}

// Runs timers and settles promises: findBy* would wait on the faked clock.
async function flush(ms = 0) {
  await act(() => vi.advanceTimersByTimeAsync(ms));
}
async function click(element: HTMLElement) {
  await act(async () => {
    fireEvent.click(element);
  });
  await flush();
}

async function openDrawer(): Promise<HTMLElement> {
  const zone1 = screen.getByRole("region", { name: "Zone 1: Telemetry and dispatch" });
  await click(within(zone1).getByRole("button", { name: "New Build Interview" }));
  await flush();
  return screen.getByRole("dialog", { name: "New Build Interview" });
}
function fillStep1(dialog: HTMLElement) {
  const view = within(dialog);
  fireEvent.change(view.getByLabelText("Slug"), { target: { value: SLUG } });
  fireEvent.change(view.getByLabelText("Title"), { target: { value: startFixture.run.title } });
  fireEvent.change(view.getByLabelText("Workflow"), { target: { value: "feature" } });
}
// Opens the drawer, fills step 1 and clicks the voice trigger; the start and loader resolve.
async function startVoice(): Promise<HTMLElement> {
  const dialog = await openDrawer();
  fillStep1(dialog);
  await click(within(dialog).getByRole("button", { name: VOICE_BUTTON }));
  await flush();
  return dialog;
}

beforeAll(() => {
  // Stands in for the widget's own element, which only the real script would define.
  if (customElements.get("elevenlabs-convai") === undefined) {
    customElements.define("elevenlabs-convai", class extends HTMLElement {});
  }
});

beforeEach(() => {
  vi.useFakeTimers();
  tokenStore.clear();
  loader.mockReset();
  loader.mockResolvedValue(undefined);
});

afterEach(() => {
  vi.useRealTimers();
});

describe("voice interview", () => {
  it("starts the run, then loads the widget, then reaches the same ratification with no decide before Ratify (AC-6)", async () => {
    tokenStore.set(BEARER);
    const start = deferred<Response>();
    const load = deferred<undefined>();
    loader.mockReturnValue(load.promise);
    const api = installFakeApi([
      telemetryRoute,
      ...emptyZone2Routes(),
      projectsRoute,
      { method: "POST", path: "/v1/interviews", raw: () => start.promise },
      runRoute(interviewing, runRatification),
      artifactRoute,
      decideRoute,
    ]);
    render(<Console voiceAgentId={AGENT_ID} />);
    const dialog = await openDrawer();
    fillStep1(dialog);

    await click(within(dialog).getByRole("button", { name: VOICE_BUTTON }));
    // The start is in flight: nothing is loaded yet.
    expect(calls(api)).toContain("POST /v1/interviews");
    expect(loader).not.toHaveBeenCalled();
    expect(widget()).toBeNull();
    expect(api.requestLog.find((r) => r.path === "/v1/interviews")?.body).toEqual({
      slug: SLUG,
      project_slug: "atlas-service",
      title: startFixture.run.title,
      workflow: "feature",
    });

    await act(async () => {
      start.resolve(jsonResponse(startFixture, 201));
    });
    await flush();
    // Started: the loader runs once, and the element waits for it.
    expect(loader).toHaveBeenCalledTimes(1);
    expect(widget()).toBeNull();
    expect(within(dialog).getByText("Loading the voice widget...")).toBeTruthy();

    await act(async () => {
      load.resolve(undefined);
    });
    await flush();
    const element = widget();
    expect(element).not.toBeNull();
    expect(element!.getAttribute("agent-id")).toBe(AGENT_ID);
    const variables = JSON.parse(element!.getAttribute("dynamic-variables") ?? "null") as unknown;
    expect(variables).toEqual({
      run_slug: SLUG,
      project_slug: "atlas-service",
      run_title: startFixture.run.title,
    });
    // No credential anywhere on the element.
    expect(Array.from(element!.attributes).map((a) => a.name).sort()).toEqual([
      "agent-id",
      "dynamic-variables",
    ]);
    expect(element!.outerHTML).not.toContain(BEARER);
    expect(element!.outerHTML.toLowerCase()).not.toMatch(/bearer|token|secret|authorization/);

    // The first read (still interviewing) shows what the agent captured, display only.
    const captured = within(dialog).getByRole("list", { name: "Captured decisions" });
    expect(within(captured).getAllByRole("listitem").map((li) => li.textContent)).toEqual([
      `outcome -> ${OUTCOME}`,
    ]);
    expect(within(dialog).queryByRole("heading", { name: /^Written spec v/ })).toBeNull();

    // The agent finishes: the next read finds spec_ratification.
    await flush(VOICE_POLL_MS);
    await flush();
    expect(within(dialog).getByRole("heading", { name: "Written spec v2" })).toBeTruthy();
    expect(widget()).toBeNull();
    const group = within(dialog).getByRole("group", { name: "Decision" });
    expect(within(group).getAllByRole("button").map((b) => b.textContent)).toEqual([
      "Ratify Spec & Start Build",
      "Request Edits",
    ]);
    // Telemetry, the project menus (the drawer's and the dispatch form's) and Zone 2's run lists
    // load on their own.
    const background = new Set([
      "GET /v1/ops/telemetry",
      "GET /v1/projects",
      ...emptyZone2Routes().map((r) => `GET ${r.path}`),
    ]);
    expect(calls(api).filter((c) => !background.has(c))).toEqual([
      "POST /v1/interviews",
      `GET ${RUN_PATH}`,
      `GET ${RUN_PATH}`,
      `GET ${ARTIFACT_PATH}`,
    ]);
    expect(hasBuildRequest(api)).toBe(false);

    // The poll stopped at ratification: time passing reads nothing more.
    await flush(VOICE_POLL_MS * 5);
    expect(runReads(api)).toBe(2);
    expect(hasBuildRequest(api)).toBe(false);

    await click(within(group).getByRole("button", { name: "Ratify Spec & Start Build" }));
    expect(within(dialog).getByText("Build queued")).toBeTruthy();
    const decides = api.requestLog.filter((r) => /\/decide$/.test(r.path));
    expect(decides.map((r) => [r.path, r.body])).toEqual([[DECIDE_PATH, { decision: "approve" }]]);
    expect(calls(api)).not.toContain("POST /v1/runs");
  });

  it("hides the trigger when no agent id is configured (AC-7 i)", async () => {
    const api = installFakeApi([
      telemetryRoute,
      ...emptyZone2Routes(),
      projectsRoute,
    ]);
    render(<Console voiceAgentId={null} />);
    const dialog = await openDrawer();

    expect(within(dialog).getByRole("button", { name: "Start text interview" })).toBeTruthy();
    expect(within(dialog).queryByRole("button", { name: VOICE_BUTTON })).toBeNull();
    expect(screen.queryByRole("button", { name: VOICE_BUTTON })).toBeNull();
    expect(loader).not.toHaveBeenCalled();
    expect(calls(api)).not.toContain("POST /v1/interviews");
  });

  it("loads nothing until the trigger is clicked (AC-7 ii)", async () => {
    const api = installFakeApi([
      telemetryRoute,
      ...emptyZone2Routes(),
      projectsRoute,
    ]);
    render(<Console voiceAgentId={AGENT_ID} />);
    await flush();
    expect(loader).not.toHaveBeenCalled();

    const dialog = await openDrawer();
    fillStep1(dialog);
    await flush(VOICE_POLL_MS * 3);

    // One step 1 form holds both ways in.
    const form = within(dialog).getByRole("form", { name: "Start an interview" });
    expect(within(form).getByRole("button", { name: "Start text interview" })).toBeTruthy();
    expect(within(form).getByRole("button", { name: VOICE_BUTTON })).toBeTruthy();
    expect(loader).toHaveBeenCalledTimes(0);
    expect(widgetScripts()).toEqual([]);
    expect(widget()).toBeNull();
    expect(calls(api)).not.toContain("POST /v1/interviews");
  });

  it("never calls the loader when the start fails or the form is incomplete", async () => {
    const api = installFakeApi([
      telemetryRoute,
      ...emptyZone2Routes(),
      projectsRoute,
      { method: "POST", path: "/v1/interviews", response: { status: 409, body: { error: "slug_taken" } } },
    ]);
    render(<Console voiceAgentId={AGENT_ID} />);
    const dialog = await openDrawer();

    // Required fields empty: the voice trigger asks for them and sends nothing.
    await click(within(dialog).getByRole("button", { name: VOICE_BUTTON }));
    expect(calls(api)).not.toContain("POST /v1/interviews");

    fillStep1(dialog);
    await click(within(dialog).getByRole("button", { name: VOICE_BUTTON }));
    expect(calls(api).filter((c) => c === "POST /v1/interviews")).toHaveLength(1);
    expect(within(dialog).getByRole("alert")).toBeTruthy();
    expect(loader).not.toHaveBeenCalled();
    expect(widget()).toBeNull();
    // Still on step 1, ready for another try.
    expect(within(dialog).getByRole("button", { name: VOICE_BUTTON })).toHaveProperty("disabled", false);
    expect(calls(api)).not.toContain(`GET ${RUN_PATH}`);
  });

  it("shows a widget load failure and keeps the text path usable on the same run", async () => {
    loader.mockRejectedValueOnce(new Error("blocked"));
    const api = installFakeApi([
      telemetryRoute,
      ...emptyZone2Routes(),
      projectsRoute,
      startRoute,
      runRoute(interviewing),
    ]);
    render(<Console voiceAgentId={AGENT_ID} />);
    const dialog = await startVoice();

    expect(within(dialog).getByRole("alert").textContent).toBe(
      "The voice widget did not load. Try again, or finish by text.",
    );
    expect(widget()).toBeNull();

    // A retry loads again and shows the widget.
    await click(within(dialog).getByRole("button", { name: "Retry voice widget" }));
    expect(loader).toHaveBeenCalledTimes(2);
    expect(widget()).not.toBeNull();

    // Finish by text: a fresh read of the run, then the form prefilled with what the agent captured.
    const readsBefore = runReads(api);
    await click(within(dialog).getByRole("button", { name: "Finish by text" }));
    expect(runReads(api)).toBe(readsBefore + 1);
    expect((within(dialog).getByLabelText("Outcome") as HTMLTextAreaElement).value).toBe(OUTCOME);
    expect(widget()).toBeNull();
    expect(calls(api).filter((c) => c === "POST /v1/interviews")).toHaveLength(1);
    expect(hasBuildRequest(api)).toBe(false);
  });

  it("goes to ratification, not the form, when Finish by text finds the agent already finished", async () => {
    const api = installFakeApi([
      telemetryRoute,
      ...emptyZone2Routes(),
      projectsRoute,
      startRoute,
      runRoute(interviewing, runRatification),
      artifactRoute,
    ]);
    render(<Console voiceAgentId={AGENT_ID} />);
    const dialog = await startVoice();
    expect(runReads(api)).toBe(1);

    // The agent finished between polls: the reread finds spec_ratification.
    await click(within(dialog).getByRole("button", { name: "Finish by text" }));
    await flush();
    expect(within(dialog).getByRole("heading", { name: "Written spec v2" })).toBeTruthy();
    expect(within(dialog).queryByLabelText("Outcome")).toBeNull();
    expect(hasBuildRequest(api)).toBe(false);
  });

  it("stops polling on a cancelled status even while the phase still reads interview", async () => {
    // Not what the API sends today (it sets both together); pins the status half of the stop rule.
    const cancelledMidInterview = { ...interviewing, run: { ...interviewing.run, status: "cancelled" } };
    const api = installFakeApi([
      telemetryRoute,
      ...emptyZone2Routes(),
      projectsRoute,
      startRoute,
      runRoute(interviewing, cancelledMidInterview),
    ]);
    render(<Console voiceAgentId={AGENT_ID} />);
    const dialog = await startVoice();

    await flush(VOICE_POLL_MS);
    expect(within(dialog).getByText(/so the voice interview has stopped/).textContent).toBe(
      `Run ${SLUG} has status cancelled, so the voice interview has stopped.`,
    );
    expect(widget()).toBeNull();
    await flush(VOICE_POLL_MS * 5);
    expect(runReads(api)).toBe(2);
  });

  it("stops polling at the deadline and checks again on request", async () => {
    const api = installFakeApi([
      telemetryRoute,
      ...emptyZone2Routes(),
      projectsRoute,
      startRoute,
      runRoute(interviewing),
    ]);
    render(<Console voiceAgentId={AGENT_ID} />);
    const dialog = await startVoice();
    expect(runReads(api)).toBe(1);

    await flush(VOICE_POLL_DEADLINE_MS);
    const reads = runReads(api);
    expect(within(dialog).getByRole("button", { name: "Check again" })).toBeTruthy();
    await flush(VOICE_POLL_MS * 5);
    expect(runReads(api)).toBe(reads);

    await click(within(dialog).getByRole("button", { name: "Check again" }));
    expect(runReads(api)).toBe(reads + 1);
    expect(within(dialog).queryByRole("button", { name: "Check again" })).toBeNull();
    expect(hasBuildRequest(api)).toBe(false);
  });

  it("stops polling and drops the widget when the run is cancelled, then resets on reopen", async () => {
    // The API cancels an intake run with status and phase both "cancelled"; the open grill a
    // finished interview had is left in the fixture, so Ratify must still not be offered.
    const cancelled = {
      ...runRatification,
      run: { ...runRatification.run, status: "cancelled", phase: "cancelled" },
    };
    const api = installFakeApi([
      telemetryRoute,
      ...emptyZone2Routes(),
      projectsRoute,
      startRoute,
      runRoute(interviewing, cancelled),
    ]);
    render(<Console voiceAgentId={AGENT_ID} />);
    const dialog = await startVoice();
    expect(widget()).not.toBeNull();

    await flush(VOICE_POLL_MS);
    expect(within(dialog).getByText(/so the voice interview has stopped/).textContent).toBe(
      `Run ${SLUG} has status cancelled, so the voice interview has stopped.`,
    );
    expect(widget()).toBeNull();
    expect(within(dialog).queryByRole("button", { name: "Ratify Spec & Start Build" })).toBeNull();
    await flush(VOICE_POLL_MS * 5);
    expect(runReads(api)).toBe(2);

    // Nothing is left to do, so close and reopen starts a new interview.
    await click(within(dialog).getAllByRole("button", { name: "Close" })[0]!);
    const reopened = await openDrawer();
    expect(within(reopened).getByRole("button", { name: "Start text interview" })).toBeTruthy();
    expect(within(reopened).queryByText(/voice interview has stopped/)).toBeNull();
    expect(hasBuildRequest(api)).toBe(false);
  });

  it("stops at a failed run whose phase moved on, without offering ratification", async () => {
    const failed = {
      ...runRatification,
      run: { ...runRatification.run, status: "failed", phase: "failed" },
    };
    const api = installFakeApi([
      telemetryRoute,
      ...emptyZone2Routes(),
      projectsRoute,
      startRoute,
      runRoute(interviewing, failed),
    ]);
    render(<Console voiceAgentId={AGENT_ID} />);
    const dialog = await startVoice();

    await flush(VOICE_POLL_MS);
    expect(within(dialog).getByText(/so the voice interview has stopped/).textContent).toBe(
      `Run ${SLUG} has status failed, so the voice interview has stopped.`,
    );
    expect(within(dialog).queryByRole("heading", { name: /^Written spec v/ })).toBeNull();
    expect(calls(api)).not.toContain(`GET ${ARTIFACT_PATH}`);
    expect(hasBuildRequest(api)).toBe(false);
  });

  it("stops polling and removes the widget while the drawer is closed", async () => {
    const api = installFakeApi([
      telemetryRoute,
      ...emptyZone2Routes(),
      projectsRoute,
      startRoute,
      runRoute(interviewing),
    ]);
    render(<Console voiceAgentId={AGENT_ID} />);
    const dialog = await startVoice();
    expect(widget()).not.toBeNull();
    expect(runReads(api)).toBe(1);

    await click(within(dialog).getAllByRole("button", { name: "Close" })[0]!);
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(widget()).toBeNull();
    await flush(VOICE_POLL_MS * 5);
    expect(runReads(api)).toBe(1);
    // Closing loads nothing new either.
    expect(loader).toHaveBeenCalledTimes(1);

    // Reopened: the same run's widget is back and polling resumes, with no second script load.
    await openDrawer();
    expect(widget()).not.toBeNull();
    expect(widget()!.getAttribute("dynamic-variables")).toContain(SLUG);
    expect(runReads(api)).toBe(2);
    await flush(VOICE_POLL_MS);
    expect(runReads(api)).toBe(3);
    expect(loader).toHaveBeenCalledTimes(1);
  });
});

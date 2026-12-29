import { act, fireEvent, render, screen, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { installFakeApi, type FakeApi, type FakeRoute } from "../../../../tests/fakeApi";
import { emptyZone2Routes } from "../../../../tests/zone2Routes";
import artifactV2 from "../../../../tests/fixtures/artifact-spec-v2.json";
import finishFixture from "../../../../tests/fixtures/interview-finish.json";
import startFixture from "../../../../tests/fixtures/interview-start.json";
import projects from "../../../../tests/fixtures/projects.json";
import runRatification from "../../../../tests/fixtures/run-ratification.json";
import telemetry from "../../../../tests/fixtures/telemetry.json";
import { tokenStore } from "../../../lib/auth/token";
import { Console } from "../../Console";
import { InterviewDrawer } from "../InterviewDrawer";
import { RatificationView } from "../RatificationView";
import { SpecMarkdown } from "../SpecMarkdown";

const SLUG = startFixture.run.slug;
const XSS = "<img src=x onerror=alert(1)>";
const ANSWERS = {
  outcome: "Exports stay under the 30 s gateway timeout.",
  scope: `The export endpoint and its worker. ${XSS}`,
  non_goals: "No change to the import path.",
  risk_surfaces: "Customer data leaving the service.",
  acceptance_criteria: "A 50k-row export completes in pages.",
};
const LABELS = {
  outcome: "Outcome",
  scope: "Scope",
  non_goals: "Non-goals",
  risk_surfaces: "Risk surfaces",
  acceptance_criteria: "Acceptance criteria",
} as const;
type Slot = keyof typeof LABELS;
const SLOT_ORDER = Object.keys(LABELS) as Slot[];
const allDecisions = SLOT_ORDER.map((slot) => ({ key: slot, value: ANSWERS[slot] }));

const ANSWERS_PATH = `/v1/interviews/${SLUG}/answers`;
const FINISH_PATH = `/v1/interviews/${SLUG}/finish`;
const RUN_PATH = `/v1/runs/${SLUG}`;
const DECIDE_PATH = `/v1/checkpoints/${finishFixture.checkpoint.id}/decide`;

const projectsRoute: FakeRoute = { method: "GET", path: "/v1/projects", response: { body: projects } };
const startRoute: FakeRoute = {
  method: "POST",
  path: "/v1/interviews",
  response: { status: 201, body: startFixture },
};
// Echoes the turn: every slot answered so far is a decision; missing is whatever is left.
function answersRoute(): FakeRoute {
  const held = new Map<string, string>();
  return {
    method: "POST",
    path: ANSWERS_PATH,
    handler: (request) => {
      const body = request.body as { answers: { slot: string; value: string }[] };
      for (const a of body.answers) {
        held.set(a.slot, a.value);
      }
      return {
        body: {
          run: startFixture.run,
          decisions: [...held].map(([key, value]) => ({ key, value })),
          missing_slots: SLOT_ORDER.filter((slot) => !held.has(slot)),
        },
      };
    },
  };
}
const finishV1Route: FakeRoute = { method: "POST", path: FINISH_PATH, response: { body: finishFixture } };

function decideReply(decision: string, applied = true) {
  return {
    body: {
      checkpoint: {
        ...finishFixture.checkpoint,
        status: "resolved",
        decision_text: decision,
        decided_source: "web",
        resolved_at: "2026-12-21T10:06:00+00:00",
      },
      applied,
    },
  };
}
const decideRoute: FakeRoute = {
  method: "POST",
  path: DECIDE_PATH,
  handler: (request) => decideReply((request.body as { decision: string }).decision),
};

function calls(api: FakeApi): string[] {
  return api.requestLog.map((r) => `${r.method} ${r.path}`);
}
function bodiesFor(api: FakeApi, method: string, path: string): unknown[] {
  return api.requestLog.filter((r) => r.method === method && r.path === path).map((r) => r.body);
}
function hasBuildRequest(api: FakeApi): boolean {
  return api.requestLog.some(
    (r) =>
      (r.method === "POST" && r.path === "/v1/runs") ||
      (r.method === "POST" && /^\/v1\/checkpoints\/[^/]+\/decide$/.test(r.path)),
  );
}

function slotBox(slot: Slot): HTMLTextAreaElement {
  return screen.getByLabelText(LABELS[slot]) as HTMLTextAreaElement;
}
function setSlot(slot: Slot, value: string) {
  fireEvent.change(slotBox(slot), { target: { value } });
}
async function click(name: string | RegExp) {
  await act(async () => {
    fireEvent.click(screen.getByRole("button", { name }));
  });
}

function renderDrawer(resumeSlug: string | null = null) {
  return render(<InterviewDrawer open onClose={() => {}} resumeSlug={resumeSlug} voiceAgentId={null} />);
}

// `root` scopes the step 1 fields; the Console's New Build form has the same labels.
async function startInterview(root: HTMLElement = document.body) {
  const view = within(root);
  await view.findByLabelText("Slug");
  fireEvent.change(view.getByLabelText("Slug"), { target: { value: SLUG } });
  fireEvent.change(view.getByLabelText("Title"), { target: { value: startFixture.run.title } });
  fireEvent.change(view.getByLabelText("Workflow"), { target: { value: "feature" } });
  await click("Start text interview");
  await screen.findByLabelText(LABELS.outcome);
}

async function answerAllAndFinish() {
  for (const slot of SLOT_ORDER) {
    setSlot(slot, ANSWERS[slot]);
  }
  await click("Save answers");
  await screen.findByText("Still needed: nothing. Every section has an answer.");
  await click("Finish and draft spec");
  await screen.findByRole("heading", { name: /^Written spec v/ });
}

function deferred<T>() {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>((r) => {
    resolve = r;
  });
  return { promise, resolve };
}

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json" },
  });
}

beforeEach(() => {
  tokenStore.clear();
});

describe("text interview drawer", () => {
  it("lands on ratification after five answers and decides only on the Ratify click", async () => {
    const api = installFakeApi([projectsRoute, startRoute, answersRoute(), finishV1Route, decideRoute]);
    renderDrawer();

    await startInterview();
    expect(bodiesFor(api, "POST", "/v1/interviews")).toEqual([
      { slug: SLUG, project_slug: "atlas-service", title: startFixture.run.title, workflow: "feature" },
    ]);
    expect(screen.getByRole("status", { name: "Still needed" }).textContent).toBe(
      "Still needed: Outcome, Scope, Non-goals, Risk surfaces, Acceptance criteria",
    );
    expect(screen.getByRole("button", { name: "Finish and draft spec" })).toHaveProperty(
      "disabled",
      true,
    );

    await answerAllAndFinish();

    // One answers turn holding all five sections, in canonical order, plus the empty question.
    expect(bodiesFor(api, "POST", ANSWERS_PATH)).toEqual([
      { answers: SLOT_ORDER.map((slot) => ({ slot, value: ANSWERS[slot] })), question: "" },
    ]);
    expect(screen.getByRole("heading", { name: "Written spec v1" })).toBeTruthy();
    const decisions = screen.getByRole("list", { name: "Decisions" });
    expect(within(decisions).getAllByRole("listitem").map((li) => li.textContent)).toEqual(
      SLOT_ORDER.map((slot) => `${slot} -> ${ANSWERS[slot]}`),
    );
    // The spec renders as Markdown: its sections are real headings.
    expect(screen.getByRole("heading", { level: 2, name: "Risk surfaces" })).toBeTruthy();
    expect(screen.getByText("Customer data leaving the service.")).toBeTruthy();
    expect(screen.getByText(finishFixture.checkpoint.question)).toBeTruthy();
    // The checkpoint's own options, by ordinal, with the grill labels.
    const group = screen.getByRole("group", { name: "Decision" });
    expect(within(group).getAllByRole("button").map((b) => b.textContent)).toEqual([
      "Ratify Spec & Start Build",
      "Request Edits",
    ]);

    expect(calls(api)).toEqual([
      "GET /v1/projects",
      "POST /v1/interviews",
      `POST ${ANSWERS_PATH}`,
      `POST ${FINISH_PATH}`,
    ]);
    expect(hasBuildRequest(api)).toBe(false);

    await click("Ratify Spec & Start Build");

    expect(await screen.findByText("Build queued")).toBeTruthy();
    expect(bodiesFor(api, "POST", DECIDE_PATH)).toEqual([{ decision: "approve" }]);
    expect(calls(api).filter((c) => c.includes("/decide"))).toEqual([`POST ${DECIDE_PATH}`]);
    expect(calls(api)).not.toContain("POST /v1/runs");
  });

  it("renders a slot's HTML and the external context as plain text", async () => {
    installFakeApi([projectsRoute, startRoute, answersRoute(), finishV1Route]);
    const { container } = renderDrawer();

    await startInterview();
    const context = screen.getByRole("region", { name: "External context" });
    expect(context.textContent).toContain(startFixture.external_context.text);
    expect(context.querySelector("strong, b, em")).toBeNull();
    expect(within(context).getByText("Truncated by the API.")).toBeTruthy();

    await answerAllAndFinish();

    // The payload sits in the spec Markdown and in the decisions: both show it as text.
    expect(container.querySelector("img")).toBeNull();
    expect(document.querySelector("img")).toBeNull();
    const spec = screen.getByText(/The export endpoint and its worker\./, { selector: "p" });
    expect(spec.textContent).toBe(`The export endpoint and its worker. ${XSS}`);
    expect(screen.getByText(`scope -> ${ANSWERS.scope}`)).toBeTruthy();
  });

  it("sends a revise, reloads the run into the form and shows v2 after one more turn", async () => {
    const revisedRun = {
      ...runRatification,
      run: { ...runRatification.run, status: "awaiting_human", phase: "interview" },
      decisions: [...allDecisions, { key: "intake_channel", value: "web" }],
    };
    const finishV2 = {
      ...finishFixture,
      spec: artifactV2.artifact,
      checkpoint: { ...finishFixture.checkpoint, id: 302, seq_no: 2, artifact_version_id: 902 },
    };
    let finishes = 0;
    const api = installFakeApi([
      projectsRoute,
      startRoute,
      answersRoute(),
      decideRoute,
      { method: "GET", path: RUN_PATH, response: { body: revisedRun } },
      {
        method: "POST",
        path: FINISH_PATH,
        handler: () => {
          finishes += 1;
          return { body: finishes === 1 ? finishFixture : finishV2 };
        },
      },
    ]);
    renderDrawer();
    await startInterview();
    await answerAllAndFinish();

    await click("Request Edits");

    // Back on the form, prefilled from the run's decisions; the unknown key is ignored.
    await screen.findByLabelText(LABELS.non_goals);
    for (const slot of SLOT_ORDER) {
      expect(slotBox(slot).value).toBe(ANSWERS[slot]);
    }
    expect(bodiesFor(api, "POST", DECIDE_PATH)).toEqual([{ decision: "revise" }]);
    expect(screen.queryByText("Build queued")).toBeNull();
    expect(screen.getByRole("status", { name: "Still needed" }).textContent).toBe(
      "Still needed: known after the next save.",
    );

    // Finish sends the one edited section first, then finishes.
    setSlot("acceptance_criteria", "A 50k-row export completes in pages of 5k.");
    await click("Finish and draft spec");

    expect(await screen.findByRole("heading", { name: "Written spec v2" })).toBeTruthy();
    expect(bodiesFor(api, "POST", ANSWERS_PATH)).toEqual([
      { answers: SLOT_ORDER.map((slot) => ({ slot, value: ANSWERS[slot] })), question: "" },
      {
        answers: [{ slot: "acceptance_criteria", value: "A 50k-row export completes in pages of 5k." }],
        question: "",
      },
    ]);
    expect(calls(api)).toEqual([
      "GET /v1/projects",
      "POST /v1/interviews",
      `POST ${ANSWERS_PATH}`,
      `POST ${FINISH_PATH}`,
      `POST ${DECIDE_PATH}`,
      `GET ${RUN_PATH}`,
      `POST ${ANSWERS_PATH}`,
      `POST ${FINISH_PATH}`,
    ]);
    expect(screen.getByText("A 50k-row export completes in pages of 5k.", { selector: "p" })).toBeTruthy();
  });

  it("holds the option buttons disabled while a decide is pending, busy only on the one clicked", async () => {
    const reply = deferred<Response>();
    const api = installFakeApi([
      projectsRoute,
      startRoute,
      answersRoute(),
      finishV1Route,
      { method: "POST", path: DECIDE_PATH, raw: () => reply.promise },
    ]);
    renderDrawer();
    await startInterview();
    await answerAllAndFinish();

    await click("Ratify Spec & Start Build");
    const group = screen.getByRole("group", { name: "Decision" });
    const buttons = within(group).getAllByRole("button");
    expect(buttons).toHaveLength(2);
    for (const button of buttons) {
      expect(button).toHaveProperty("disabled", true);
      const clicked = button.textContent === "Ratify Spec & Start Build";
      expect(button.getAttribute("aria-busy")).toBe(clicked ? "true" : "false");
    }
    await click("Ratify Spec & Start Build");
    await click("Request Edits");
    expect(calls(api).filter((c) => c.includes("/decide"))).toEqual([`POST ${DECIDE_PATH}`]);

    await act(async () => {
      reply.resolve(jsonResponse(decideReply("approve").body));
    });
    expect(await screen.findByText("Build queued")).toBeTruthy();
    expect(calls(api).filter((c) => c.includes("/decide"))).toHaveLength(1);
  });

  it("asks before Start a new interview drops unsaved answers: Keep holds them, Confirm discards", async () => {
    installFakeApi([projectsRoute, startRoute, answersRoute()]);
    renderDrawer();
    await startInterview();
    const confirmGroup = () =>
      screen.queryByRole("group", { name: "Discard the unsaved answers and start a new interview?" });

    setSlot("outcome", ANSWERS.outcome);
    await click("Start a new interview");
    expect(confirmGroup()).not.toBeNull();
    expect(document.activeElement?.textContent).toBe("Keep");

    await click("Keep");
    expect(confirmGroup()).toBeNull();
    expect(slotBox("outcome").value).toBe(ANSWERS.outcome);
    expect(document.activeElement).toBe(screen.getByRole("button", { name: "Start a new interview" }));

    await click("Start a new interview");
    await click("Confirm");
    expect(confirmGroup()).toBeNull();
    expect(await screen.findByRole("button", { name: "Start text interview" })).toBeTruthy();
    expect(screen.queryByLabelText(LABELS.outcome)).toBeNull();
  });

  it("starts a new interview at once when every answer is saved", async () => {
    const api = installFakeApi([projectsRoute, startRoute, answersRoute()]);
    renderDrawer();
    await startInterview();

    setSlot("outcome", ANSWERS.outcome);
    await click("Save answers");
    await screen.findByText("Saved.");
    expect(bodiesFor(api, "POST", ANSWERS_PATH)).toHaveLength(1);

    await click("Start a new interview");
    expect(screen.queryByRole("group", { name: /Discard the unsaved answers/ })).toBeNull();
    expect(await screen.findByRole("button", { name: "Start text interview" })).toBeTruthy();
  });

  it("sends no answers turn when nothing changed and never sends a blank section", async () => {
    const api = installFakeApi([projectsRoute, startRoute, answersRoute()]);
    renderDrawer();
    await startInterview();

    await click("Save answers");
    expect(screen.getByText("No section changed since the last save.")).toBeTruthy();
    expect(bodiesFor(api, "POST", ANSWERS_PATH)).toEqual([]);

    setSlot("outcome", "   \n  ");
    setSlot("scope", "  The export endpoint only.  ");
    await click("Save answers");
    await screen.findByText("Saved.");
    expect(bodiesFor(api, "POST", ANSWERS_PATH)).toEqual([
      { answers: [{ slot: "scope", value: "The export endpoint only." }], question: "" },
    ]);

    // Same text again, give or take whitespace: still unchanged, so still no request.
    setSlot("scope", "The export endpoint only.\n");
    await click("Save answers");
    expect(screen.getByText("No section changed since the last save.")).toBeTruthy();
    expect(bodiesFor(api, "POST", ANSWERS_PATH)).toHaveLength(1);

    // Clearing a saved section is a blank value: it is not sent (the API refuses blanks).
    setSlot("scope", "  \n ");
    expect(
      screen.getByText("A saved section cannot be cleared; the API keeps its last answer for: Scope."),
    ).toBeTruthy();
    await click("Save answers");
    expect(screen.getByText("No section changed since the last save.")).toBeTruthy();
    expect(bodiesFor(api, "POST", ANSWERS_PATH)).toHaveLength(1);
  });

  it("resumes a run already at ratification on the written spec it points at", async () => {
    const artifactPath = `/v1/runs/${SLUG}/artifacts/spec/spec.md?version_no=2`;
    const api = installFakeApi([
      { method: "GET", path: RUN_PATH, response: { body: runRatification } },
      { method: "GET", path: artifactPath, response: { body: artifactV2 } },
    ]);
    renderDrawer(SLUG);

    expect(await screen.findByRole("heading", { name: "Written spec v2" })).toBeTruthy();
    expect(screen.queryByLabelText(LABELS.outcome)).toBeNull();
    // The run read by the resume is handed on: one run read, then the spec version.
    expect(calls(api)).toEqual([`GET ${RUN_PATH}`, `GET ${artifactPath}`]);
  });

  it("resumes a run past the interview to an empty state, not the form", async () => {
    const queued = {
      ...runRatification,
      run: { ...runRatification.run, status: "queued", phase: "queued" },
      checkpoints: [{ ...runRatification.checkpoints[1]!, status: "resolved", decision_text: "approve" }],
    };
    const api = installFakeApi([{ method: "GET", path: RUN_PATH, response: { body: queued } }]);
    renderDrawer(SLUG);

    expect(await screen.findByText(/is past the interview/)).toBeTruthy();
    expect(screen.getByText(/is past the interview/).textContent).toBe(
      `Run ${SLUG} is past the interview (phase queued), so there is nothing to answer here.`,
    );
    expect(screen.queryByLabelText(LABELS.outcome)).toBeNull();
    expect(calls(api)).toEqual([`GET ${RUN_PATH}`]);
  });

  it("keeps a refused section dirty and shows the mapped error", async () => {
    let refuse = true;
    const echo = answersRoute();
    const api = installFakeApi([
      projectsRoute,
      startRoute,
      {
        method: "POST",
        path: ANSWERS_PATH,
        handler: (request) =>
          refuse ? { status: 400, body: { error: "invalid_request" } } : echo.handler!(request),
      },
    ]);
    renderDrawer();
    await startInterview();

    setSlot("outcome", "Faster exports\n===");
    await click("Save answers");
    expect((await screen.findByRole("alert")).textContent).toContain(
      "The API refused the request as invalid.",
    );
    expect(slotBox("outcome").value).toBe("Faster exports\n===");

    refuse = false;
    setSlot("outcome", "Faster exports");
    await click("Save answers");
    await screen.findByText("Saved.");
    expect(bodiesFor(api, "POST", ANSWERS_PATH)).toEqual([
      { answers: [{ slot: "outcome", value: "Faster exports\n===" }], question: "" },
      { answers: [{ slot: "outcome", value: "Faster exports" }], question: "" },
    ]);
  });

  it("resumes a run from its decisions and maps spec_incomplete on finish", async () => {
    const partial = {
      ...runRatification,
      run: { ...runRatification.run, phase: "interview" },
      decisions: [allDecisions[0], { key: "intake_channel", value: "web" }],
    };
    const api = installFakeApi([
      { method: "GET", path: RUN_PATH, response: { body: partial } },
      { method: "POST", path: FINISH_PATH, response: { status: 400, body: { error: "spec_incomplete" } } },
    ]);
    renderDrawer(SLUG);

    await screen.findByLabelText(LABELS.outcome);
    expect(slotBox("outcome").value).toBe(ANSWERS.outcome);
    expect(slotBox("scope").value).toBe("");
    // Missing sections are unknown on a resume, so Finish is enabled and the API decides.
    await click("Finish and draft spec");
    expect((await screen.findByRole("alert")).textContent).toBe("Answer every section first");
    expect(calls(api)).toEqual([`GET ${RUN_PATH}`, `POST ${FINISH_PATH}`]);
  });

  it("locks the sections while finishing and unlocks them when finish fails", async () => {
    const reply = deferred<Response>();
    installFakeApi([
      projectsRoute,
      startRoute,
      answersRoute(),
      { method: "POST", path: FINISH_PATH, raw: () => reply.promise },
    ]);
    renderDrawer();
    await startInterview();
    for (const slot of SLOT_ORDER) {
      setSlot(slot, ANSWERS[slot]);
    }
    await click("Save answers");
    await screen.findByText("Still needed: nothing. Every section has an answer.");

    await click("Finish and draft spec");
    for (const slot of SLOT_ORDER) {
      expect(slotBox(slot)).toHaveProperty("disabled", true);
    }

    await act(async () => {
      reply.resolve(jsonResponse({ error: "wrong_phase" }, 409));
    });
    expect((await screen.findByRole("alert")).textContent).toBe(
      "The run is not in a phase that allows this action.",
    );
    for (const slot of SLOT_ORDER) {
      expect(slotBox(slot)).toHaveProperty("disabled", false);
    }
    expect(slotBox("scope").value).toBe(ANSWERS.scope);
  });

  it("sends nothing while closed", async () => {
    const api = installFakeApi([]);
    // Neither a resume nor a fresh drawer (which would load projects) reads anything while closed.
    render(<InterviewDrawer open={false} onClose={() => {}} resumeSlug={SLUG} voiceAgentId={null} />);
    render(<InterviewDrawer open={false} onClose={() => {}} resumeSlug={null} voiceAgentId={null} />);
    await act(async () => {});
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(api.requestLog).toEqual([]);
  });
});

describe("option replies", () => {
  async function toRatification(decide: FakeRoute) {
    const api = installFakeApi([projectsRoute, startRoute, answersRoute(), finishV1Route, decide]);
    renderDrawer();
    await startInterview();
    await answerAllAndFinish();
    return api;
  }

  it("shows Already decided, not Build queued, when the decide was not applied", async () => {
    await toRatification({
      method: "POST",
      path: DECIDE_PATH,
      response: decideReply("revise", false),
    });
    await click("Ratify Spec & Start Build");
    expect(await screen.findByText("Already decided")).toBeTruthy();
    expect(screen.queryByText("Build queued")).toBeNull();
    expect(screen.getByRole("button", { name: "Refresh" })).toBeTruthy();
  });

  it("stays on ratification when Request Edits is answered applied: false", async () => {
    const api = await toRatification({
      method: "POST",
      path: DECIDE_PATH,
      response: decideReply("approve", false),
    });
    await click("Request Edits");
    expect(await screen.findByText("Already decided")).toBeTruthy();
    await act(async () => {});
    // Someone else's decision is not a revise: no run reload, no form.
    expect(calls(api)).not.toContain(`GET ${RUN_PATH}`);
    expect(screen.queryByLabelText(LABELS.outcome)).toBeNull();
    expect(screen.getByRole("heading", { name: "Written spec v1" })).toBeTruthy();
  });

  it("maps a 409 wrong_phase, re-enables the options and offers a refresh", async () => {
    const api = await toRatification({
      method: "POST",
      path: DECIDE_PATH,
      response: { status: 409, body: { error: "wrong_phase" } },
    });
    await click("Ratify Spec & Start Build");
    expect((await screen.findByRole("alert")).textContent).toBe(
      "The run is not in a phase that allows this action.",
    );
    expect(screen.getByRole("button", { name: "Ratify Spec & Start Build" })).toHaveProperty(
      "disabled",
      false,
    );
    expect(screen.queryByText("Build queued")).toBeNull();

    // Refresh reloads from the API, which now has no open grill.
    const noGrill = { ...runRatification, checkpoints: [runRatification.checkpoints[0]] };
    const refreshApi = installFakeApi([{ method: "GET", path: RUN_PATH, response: { body: noGrill } }]);
    await click("Refresh");
    expect(
      await screen.findByText("This run has no written spec waiting for ratification."),
    ).toBeTruthy();
    expect(calls(api)).not.toContain("POST /v1/runs");
    expect(calls(refreshApi)).toEqual([`GET ${RUN_PATH}`]);
  });
});

describe("refresh follows the run's phase", () => {
  it("returns to the prefilled form when a refresh finds the run back in the interview", async () => {
    installFakeApi([
      projectsRoute,
      startRoute,
      answersRoute(),
      finishV1Route,
      { method: "POST", path: DECIDE_PATH, response: { status: 409, body: { error: "wrong_phase" } } },
    ]);
    renderDrawer();
    await startInterview();
    await answerAllAndFinish();
    await click("Ratify Spec & Start Build");
    await screen.findByRole("alert");

    // Revised from another channel: the grill is resolved and the run is in the interview again.
    const revised = {
      ...runRatification,
      run: { ...runRatification.run, status: "awaiting_human", phase: "interview" },
      checkpoints: [runRatification.checkpoints[0]],
      decisions: allDecisions,
    };
    const api = installFakeApi([{ method: "GET", path: RUN_PATH, response: { body: revised } }]);
    await click("Refresh");

    expect(await screen.findByLabelText(LABELS.non_goals)).toBeTruthy();
    for (const slot of SLOT_ORDER) {
      expect(slotBox(slot).value).toBe(ANSWERS[slot]);
    }
    expect(screen.queryByText("This run has no written spec waiting for ratification.")).toBeNull();
    expect(calls(api)).toEqual([`GET ${RUN_PATH}`]);
    expect(calls(api)).not.toContain("POST /v1/runs");
  });
});

describe("SpecMarkdown", () => {
  it("renders image syntax as a plain link: no img element and no request", async () => {
    const api = installFakeApi([]);
    const { container } = render(
      <SpecMarkdown source={"Before ![x](https://tracker.invalid/p.png) after"} />,
    );
    await act(async () => {});
    expect(container.querySelector("img")).toBeNull();
    expect(container.querySelector("a")?.textContent).toBe("x");
    expect(container.textContent).toBe("Before !x after\n");
    expect(api.requestLog).toEqual([]);
  });

  it("opens every link in a new tab with noopener noreferrer", () => {
    const { container } = render(
      <SpecMarkdown
        source={"See [the docs](https://docs.acme.invalid/page) and ![shot](https://tracker.invalid/p.png) here"}
      />,
    );
    const links = Array.from(container.querySelectorAll("a"));
    expect(links.map((a) => a.getAttribute("href"))).toEqual([
      "https://docs.acme.invalid/page",
      "https://tracker.invalid/p.png",
    ]);
    for (const link of links) {
      expect(link.getAttribute("target")).toBe("_blank");
      expect(link.getAttribute("rel")).toBe("noopener noreferrer");
    }
  });

  it("still drops a javascript: link and escapes raw HTML", () => {
    const { container } = render(
      <SpecMarkdown source={`Click [me](javascript:alert(1)) or ${XSS}`} />,
    );
    expect(container.querySelector("a")).toBeNull();
    expect(container.querySelector("img")).toBeNull();
    expect(container.textContent).toContain(XSS);
  });
});

describe("RatificationView loading by itself", () => {
  it("reads the spec version the highest open grill checkpoint points at", async () => {
    const olderOpen = { ...runRatification.checkpoints[0], status: "open", seq_no: 0 };
    const detail = { ...runRatification, checkpoints: [...runRatification.checkpoints, olderOpen] };
    const artifactPath = `/v1/runs/${SLUG}/artifacts/spec/spec.md?version_no=2`;
    const api = installFakeApi([
      { method: "GET", path: RUN_PATH, response: { body: detail } },
      { method: "GET", path: artifactPath, response: { body: artifactV2 } },
    ]);
    const onDecided = vi.fn();
    render(<RatificationView runSlug={SLUG} onDecided={onDecided} />);

    expect(screen.getByRole("group", { name: "Loading the written spec" })).toBeTruthy();
    expect(await screen.findByRole("heading", { name: "Written spec v2" })).toBeTruthy();
    expect(calls(api)).toEqual([`GET ${RUN_PATH}`, `GET ${artifactPath}`]);
    expect(screen.getByText(runRatification.checkpoints[1]!.question)).toBeTruthy();
    // Decisions show as the API sent them, unknown keys included.
    expect(screen.getByText("intake_channel -> web")).toBeTruthy();
    expect(onDecided).not.toHaveBeenCalled();
  });

  it("shows the empty state when no grill checkpoint is open", async () => {
    const detail = { ...runRatification, checkpoints: [runRatification.checkpoints[0]] };
    const api = installFakeApi([{ method: "GET", path: RUN_PATH, response: { body: detail } }]);
    render(<RatificationView runSlug={SLUG} onDecided={() => {}} />);

    expect(
      await screen.findByText("This run has no written spec waiting for ratification."),
    ).toBeTruthy();
    expect(calls(api)).toEqual([`GET ${RUN_PATH}`]);
  });

  it("errors instead of guessing when the checkpoint's spec version is not listed", async () => {
    const detail = { ...runRatification, artifacts: [runRatification.artifacts[0]] };
    const api = installFakeApi([{ method: "GET", path: RUN_PATH, response: { body: detail } }]);
    render(<RatificationView runSlug={SLUG} onDecided={() => {}} />);

    expect((await screen.findByRole("alert")).textContent).toContain(
      "The spec version this checkpoint points at was not found.",
    );
    expect(calls(api)).toEqual([`GET ${RUN_PATH}`]);
  });
});

describe("Console interview wiring", () => {
  it("opens the drawer from Zone 1 and starts a fresh interview after a queued build", async () => {
    const api = installFakeApi([
      { method: "GET", path: "/v1/ops/telemetry", response: { body: telemetry } },
      ...emptyZone2Routes(),
      projectsRoute,
      startRoute,
      answersRoute(),
      finishV1Route,
      decideRoute,
    ]);
    render(<Console voiceAgentId={null} />);
    expect(screen.queryByRole("dialog")).toBeNull();

    const zone1 = screen.getByRole("region", { name: "Zone 1: Telemetry and dispatch" });
    await act(async () => {
      fireEvent.click(within(zone1).getByRole("button", { name: "New Build Interview" }));
    });
    const dialog = await screen.findByRole("dialog", { name: "New Build Interview" });
    await within(dialog).findByLabelText("Slug");
    fireEvent.change(within(dialog).getByLabelText("Slug"), { target: { value: SLUG } });
    fireEvent.change(within(dialog).getByLabelText("Title"), {
      target: { value: startFixture.run.title },
    });
    await act(async () => {
      fireEvent.click(within(dialog).getByRole("button", { name: "Start text interview" }));
    });
    await within(dialog).findByLabelText(LABELS.outcome);
    for (const slot of SLOT_ORDER) {
      fireEvent.change(within(dialog).getByLabelText(LABELS[slot]), {
        target: { value: ANSWERS[slot] },
      });
    }
    await act(async () => {
      fireEvent.click(within(dialog).getByRole("button", { name: "Save answers" }));
    });
    await within(dialog).findByText("Still needed: nothing. Every section has an answer.");
    await act(async () => {
      fireEvent.click(within(dialog).getByRole("button", { name: "Finish and draft spec" }));
    });
    await act(async () => {
      fireEvent.click(await within(dialog).findByRole("button", { name: "Ratify Spec & Start Build" }));
    });
    await within(dialog).findByText("Build queued");

    // Close, reopen: a queued build resets the drawer to a new interview's first step.
    await act(async () => {
      fireEvent.click(within(dialog).getAllByRole("button", { name: "Close" })[0]!);
    });
    expect(screen.queryByRole("dialog")).toBeNull();
    await act(async () => {
      fireEvent.click(within(zone1).getByRole("button", { name: "New Build Interview" }));
    });
    const reopened = await screen.findByRole("dialog", { name: "New Build Interview" });
    expect(await within(reopened).findByRole("button", { name: "Start text interview" })).toBeTruthy();
    expect(calls(api)).not.toContain("POST /v1/runs");
    expect(calls(api).filter((c) => c.includes("/decide"))).toEqual([`POST ${DECIDE_PATH}`]);
  });
  it("resets after a dead end: a refresh finds the run approved elsewhere, then close and reopen", async () => {
    const approvedElsewhere = {
      ...runRatification,
      run: { ...runRatification.run, status: "queued", phase: "queued" },
      checkpoints: [{ ...finishFixture.checkpoint, status: "resolved", decision_text: "approve" }],
    };
    const api = installFakeApi([
      { method: "GET", path: "/v1/ops/telemetry", response: { body: telemetry } },
      ...emptyZone2Routes(),
      projectsRoute,
      startRoute,
      answersRoute(),
      finishV1Route,
      { method: "POST", path: DECIDE_PATH, response: { status: 409, body: { error: "wrong_phase" } } },
      { method: "GET", path: RUN_PATH, response: { body: approvedElsewhere } },
    ]);
    render(<Console voiceAgentId={null} />);
    const zone1 = screen.getByRole("region", { name: "Zone 1: Telemetry and dispatch" });
    await act(async () => {
      fireEvent.click(within(zone1).getByRole("button", { name: "New Build Interview" }));
    });
    const dialog = await screen.findByRole("dialog", { name: "New Build Interview" });
    await startInterview(dialog);
    await answerAllAndFinish();
    await click("Ratify Spec & Start Build");
    await screen.findByRole("alert");
    await click("Refresh");
    await screen.findByText("This run has no written spec waiting for ratification.");

    await act(async () => {
      fireEvent.click(within(dialog).getAllByRole("button", { name: "Close" })[0]!);
    });
    await act(async () => {
      fireEvent.click(within(zone1).getByRole("button", { name: "New Build Interview" }));
    });
    const reopened = await screen.findByRole("dialog", { name: "New Build Interview" });
    expect(await within(reopened).findByRole("button", { name: "Start text interview" })).toBeTruthy();
    expect(within(reopened).queryByText("This run has no written spec waiting for ratification.")).toBeNull();
    expect(calls(api)).not.toContain("POST /v1/runs");
  });

  it("abandons an interview in progress with Start a new interview", async () => {
    installFakeApi([
      { method: "GET", path: "/v1/ops/telemetry", response: { body: telemetry } },
      ...emptyZone2Routes(),
      projectsRoute,
      startRoute,
    ]);
    render(<Console voiceAgentId={null} />);
    const zone1 = screen.getByRole("region", { name: "Zone 1: Telemetry and dispatch" });
    await act(async () => {
      fireEvent.click(within(zone1).getByRole("button", { name: "New Build Interview" }));
    });
    const dialog = await screen.findByRole("dialog", { name: "New Build Interview" });
    await startInterview(dialog);
    setSlot("outcome", "Half typed");

    await act(async () => {
      fireEvent.click(within(dialog).getByRole("button", { name: "Start a new interview" }));
    });
    // The half-typed section is unsaved, so the drawer asks before dropping it.
    await act(async () => {
      fireEvent.click(within(dialog).getByRole("button", { name: "Confirm" }));
    });
    expect(await within(dialog).findByRole("button", { name: "Start text interview" })).toBeTruthy();
    expect(within(dialog).queryByLabelText(LABELS.outcome)).toBeNull();
    expect((within(dialog).getByLabelText("Slug") as HTMLInputElement).value).toBe("");
  });
});

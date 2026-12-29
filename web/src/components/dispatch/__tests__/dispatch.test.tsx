import { act, fireEvent, render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it } from "vitest";
import { installFakeApi, type FakeRoute } from "../../../../tests/fakeApi";
import projectsFixture from "../../../../tests/fixtures/projects.json";
import runCreated from "../../../../tests/fixtures/run-created.json";
import { tokenStore } from "../../../lib/auth/token";
import { DispatchForm } from "../DispatchForm";

const baseProject = projectsFixture.projects[0]!;
// Two projects in a non-alphabetical order, so the menu must keep the response order.
const projects = {
  projects: [
    { ...baseProject, id: 9, slug: "zephyr-gateway", github_repo: "acme-org/zephyr-gateway" },
    baseProject,
  ],
};

const projectsRoute: FakeRoute = { method: "GET", path: "/v1/projects", response: { body: projects } };
const createRoute: FakeRoute = {
  method: "POST",
  path: "/v1/runs",
  response: { status: 201, body: runCreated },
};

async function fillAndSubmit(brief: string) {
  await screen.findByLabelText("Slug");
  fireEvent.change(screen.getByLabelText("Project"), { target: { value: "atlas-service" } });
  fireEvent.change(screen.getByLabelText("Slug"), { target: { value: "atlas-retry-budget" } });
  fireEvent.change(screen.getByLabelText("Title"), { target: { value: "Cap the retry budget" } });
  if (brief !== "") {
    fireEvent.change(screen.getByLabelText("Brief (optional)"), { target: { value: brief } });
  }
  await act(async () => {
    fireEvent.click(screen.getByRole("button", { name: "Queue build" }));
  });
}

beforeEach(() => {
  tokenStore.clear();
});

describe("DispatchForm", () => {
  it("fills the project menu from one projects call, in response order", async () => {
    const api = installFakeApi([projectsRoute]);
    render(<DispatchForm />);

    const select = await screen.findByLabelText("Project");
    const options = Array.from(select.querySelectorAll("option")).map((o) => o.value);
    expect(options).toEqual(["zephyr-gateway", "atlas-service"]);
    expect((select as HTMLSelectElement).value).toBe("zephyr-gateway");

    const workflow = screen.getByLabelText("Workflow") as HTMLSelectElement;
    expect(workflow.value).toBe("build-review-cold");
    expect(Array.from(workflow.options).map((o) => o.value).sort()).toEqual([
      "bug-fix",
      "build-review-cold",
      "bureau-lite",
      "code-review",
      "execute-plan",
      "feature",
    ]);
    expect(api.requestLog.map((r) => `${r.method} ${r.path}`)).toEqual(["GET /v1/projects"]);
  });

  it("sends one createRun with exactly the four keys when the brief is empty", async () => {
    const api = installFakeApi([projectsRoute, createRoute]);
    render(<DispatchForm />);

    await fillAndSubmit("");

    const status = await screen.findByRole("status");
    expect(status.textContent).toBe("Build queued: atlas-retry-budget");
    expect(api.requestLog.map((r) => `${r.method} ${r.path}`)).toEqual([
      "GET /v1/projects",
      "POST /v1/runs",
    ]);
    expect(api.requestLog[1]?.body).toEqual({
      slug: "atlas-retry-budget",
      project_slug: "atlas-service",
      title: "Cap the retry budget",
      workflow: "build-review-cold",
    });
    // The direct path: no interview is started and no checkpoint is decided.
    expect(api.requestLog.some((r) => r.path.startsWith("/v1/interviews"))).toBe(false);
    expect(api.requestLog.some((r) => r.path.endsWith("/decide"))).toBe(false);
  });

  it("sends the first project in the response when the menu is left alone", async () => {
    const api = installFakeApi([projectsRoute, createRoute]);
    render(<DispatchForm />);

    await screen.findByLabelText("Slug");
    fireEvent.change(screen.getByLabelText("Slug"), { target: { value: "atlas-retry-budget" } });
    fireEvent.change(screen.getByLabelText("Title"), { target: { value: "Cap the retry budget" } });
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Queue build" }));
    });

    await screen.findByRole("status");
    expect(api.requestLog[1]?.body).toMatchObject({ project_slug: projects.projects[0]!.slug });
    expect(projects.projects[0]!.slug).toBe("zephyr-gateway");
  });

  it("adds initial_prompt only when a brief is given", async () => {
    const api = installFakeApi([projectsRoute, createRoute]);
    render(<DispatchForm />);
    fireEvent.change(await screen.findByLabelText("Workflow"), { target: { value: "bug-fix" } });

    await fillAndSubmit("Retries loop forever on a 503.");

    await screen.findByRole("status");
    expect(api.requestLog.filter((r) => r.method === "POST")).toHaveLength(1);
    expect(api.requestLog[1]?.body).toEqual({
      slug: "atlas-retry-budget",
      project_slug: "atlas-service",
      title: "Cap the retry budget",
      workflow: "bug-fix",
      initial_prompt: "Retries loop forever on a 503.",
    });
  });

  it("shows the mapped message and field lines when createRun is refused", async () => {
    installFakeApi([
      projectsRoute,
      {
        method: "POST",
        path: "/v1/runs",
        response: {
          status: 422,
          body: {
            error: "invalid_request",
            fields: [{ loc: ["body", "slug"], msg: "String should match pattern" }],
          },
        },
      },
    ]);
    render(<DispatchForm />);

    await fillAndSubmit("");

    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toContain("The API refused the request as invalid.");
    expect(alert.textContent).toContain("body.slug: String should match pattern");
    expect(screen.queryByRole("status")).toBeNull();
  });

  it("is busy while projects load, then says so when there are none", async () => {
    let release: (response: Response) => void = () => undefined;
    installFakeApi([
      {
        method: "GET",
        path: "/v1/projects",
        raw: () =>
          new Promise<Response>((resolve) => {
            release = resolve;
          }),
      },
    ]);
    render(<DispatchForm />);

    expect(
      screen.getByRole("group", { name: "Loading projects" }).getAttribute("aria-busy"),
    ).toBe("true");
    release(new Response(JSON.stringify({ projects: [] }), { status: 200 }));

    expect(await screen.findByText(/No projects are registered yet/)).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Queue build" })).toBeNull();
  });

  it("retries the project load from the error state", async () => {
    let calls = 0;
    const api = installFakeApi([
      {
        method: "GET",
        path: "/v1/projects",
        handler: () => {
          calls += 1;
          return calls === 1 ? { status: 503, body: { error: "storage_unavailable" } } : { body: projects };
        },
      },
    ]);
    render(<DispatchForm />);

    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toContain("The API cannot reach its database right now.");
    fireEvent.click(screen.getByRole("button", { name: "Retry" }));

    expect(await screen.findByLabelText("Project")).toBeTruthy();
    expect(api.requestLog).toHaveLength(2);
  });

  it("shows an error when projects fail, and loads again once a bearer is saved", async () => {
    let calls = 0;
    const api = installFakeApi([
      {
        method: "GET",
        path: "/v1/projects",
        handler: () => {
          calls += 1;
          return calls === 1 ? { status: 401, body: { error: "unauthorized" } } : { body: projects };
        },
      },
    ]);
    render(<DispatchForm />);

    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toContain("Your bearer token is missing or has expired.");

    await act(async () => {
      tokenStore.set("test-bearer-token");
    });

    expect(await screen.findByLabelText("Project")).toBeTruthy();
    expect(api.requestLog).toHaveLength(2);
    expect(api.requestLog[1]?.headers.authorization).toBe("Bearer test-bearer-token");
  });
});

import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it } from "vitest";
import { installFakeApi, type FakeApi, type FakeRoute } from "../../../../tests/fakeApi";
import probesFixture from "../../../../tests/fixtures/probes.json";
import projects from "../../../../tests/fixtures/projects.json";
import routingFixture from "../../../../tests/fixtures/routing-policy.json";
import telemetryHostNull from "../../../../tests/fixtures/telemetry-host-null.json";
import telemetry from "../../../../tests/fixtures/telemetry.json";
import { emptyZone2Routes, PROBES_PATH, ROUTING_PATH } from "../../../../tests/zone2Routes";
import type { Probe, RoutingPolicy } from "../../../lib/api/types";
import { tokenStore } from "../../../lib/auth/token";
import { ERROR_MESSAGES, messageForCode } from "../../../lib/errors";
import { Console } from "../../Console";
import { OpsPanel } from "../OpsPanel";

const probes = probesFixture.probes as Probe[];
const routing = routingFixture as RoutingPolicy;
const atlasHealth = probes[0]!;

const HOST_LABELS = [
  "Load avg 1m",
  "Load avg 5m",
  "Load avg 15m",
  "CPU count",
  "Cgroup memory current (bytes)",
  "Cgroup memory max (bytes)",
  "Cgroup CPU quota (cores)",
];

const probesDisabled = { status: 403, body: { error: "probes_disabled" } };

beforeEach(() => {
  tokenStore.clear();
});

function routes(over: { telemetry?: unknown; probes?: Probe[]; routing?: RoutingPolicy } = {}): FakeRoute[] {
  return [
    { method: "GET", path: "/v1/ops/telemetry", response: { body: over.telemetry ?? telemetry } },
    { method: "GET", path: PROBES_PATH, response: { body: { probes: over.probes ?? probes } } },
    { method: "GET", path: ROUTING_PATH, response: { body: over.routing ?? routing } },
  ];
}

const calls = (api: FakeApi) => api.requestLog.map((r) => `${r.method} ${r.path}`);
const probeLists = (api: FakeApi) => calls(api).filter((c) => c === `GET ${PROBES_PATH}`).length;

/** The value shown under one host telemetry label. */
function hostValue(label: string): string | null {
  const section = screen.getByRole("region", { name: "Host telemetry" });
  const term = within(section).getByText(label, { selector: "dt" });
  return term.parentElement?.querySelector("dd")?.textContent ?? null;
}

function probeCard(slug: string): HTMLElement {
  return screen.getByRole("listitem", { name: `Probe ${slug}` });
}

/** Delete, then Confirm on the inline step that follows. */
function confirmDelete(slug: string) {
  const card = probeCard(slug);
  fireEvent.click(within(card).getByRole("button", { name: `Delete ${slug}` }));
  const confirm = within(card).getByRole("group", { name: `Delete probe ${slug}?` });
  fireEvent.click(within(confirm).getByRole("button", { name: "Confirm" }));
}

/** The value shown under one label on a probe card. */
function cardValue(slug: string, label: string): string | null {
  const term = within(probeCard(slug)).getByText(label, { selector: "dt" });
  return term.parentElement?.querySelector("dd")?.textContent ?? null;
}

async function renderPanel(api: FakeRoute[]): Promise<FakeApi> {
  const fake = installFakeApi(api);
  render(<OpsPanel />);
  await screen.findByRole("list", { name: "Probes" }).catch(() => undefined);
  return fake;
}

/** Rows of one routing table, as text cells, header row excluded. */
function tableRows(caption: string): string[][] {
  const table = screen.getByRole("table", { name: caption });
  return within(table)
    .getAllByRole("row")
    .slice(1)
    .map((row) => within(row).getAllByRole("cell").map((cell) => cell.textContent ?? ""));
}

function fillForm(values: { slug: string; name: string; url: string; status: string; enabled: boolean }) {
  const form = screen.getByRole("form", { name: "Add probe" });
  fireEvent.change(within(form).getByLabelText("Slug"), { target: { value: values.slug } });
  fireEvent.change(within(form).getByLabelText("Display name"), { target: { value: values.name } });
  fireEvent.change(within(form).getByLabelText("Target URL"), { target: { value: values.url } });
  fireEvent.change(within(form).getByLabelText("Expected status"), { target: { value: values.status } });
  const enabled = within(form).getByLabelText("Enabled") as HTMLInputElement;
  if (enabled.checked !== values.enabled) {
    fireEvent.click(enabled);
  }
  return form;
}

describe("Zone 4 telemetry (AC-24)", () => {
  it("shows pending jobs and every host field as returned, and n/a for nulls", async () => {
    await renderPanel(routes());
    await screen.findByRole("region", { name: "Host telemetry" });
    await waitFor(() => expect(hostValue("Pending jobs")).toBe("2"));
    expect(hostValue("Load avg 1m")).toBe("0.42");
    expect(hostValue("Load avg 5m")).toBe("0.38");
    expect(hostValue("Load avg 15m")).toBe("0.3");
    expect(hostValue("CPU count")).toBe("4");
    expect(hostValue("Cgroup memory current (bytes)")).toBe("n/a");
    expect(hostValue("Cgroup memory max (bytes)")).toBe("n/a");
    expect(hostValue("Cgroup CPU quota (cores)")).toBe("n/a");
  });

  it("shows n/a for each null host field and a real 0 as 0", async () => {
    await renderPanel(routes({ telemetry: telemetryHostNull }));
    await waitFor(() => expect(hostValue("Pending jobs")).toBe("0"));
    for (const label of HOST_LABELS) {
      expect(hostValue(label), label).toBe("n/a");
    }
  });

  it("shows an error when telemetry fails", async () => {
    installFakeApi([
      { method: "GET", path: "/v1/ops/telemetry", response: { status: 500, body: { error: "internal" } } },
      ...routes().slice(1),
    ]);
    render(<OpsPanel />);
    const section = screen.getByRole("region", { name: "Host telemetry" });
    expect((await within(section).findByRole("alert")).textContent).toContain(ERROR_MESSAGES.internal);
  });
});

describe("Health probes (AC-14, AC-19)", () => {
  it("shows the empty state when the API lists no probes", async () => {
    await renderPanel(routes({ probes: [] }));
    expect(await screen.findByText("No probes yet. Add one below.")).toBeTruthy();
    expect(screen.queryByRole("list", { name: "Probes" })).toBeNull();
  });

  it("shows one card per probe, with fields as returned and n/a for nulls", async () => {
    await renderPanel(routes());
    expect(screen.getAllByRole("listitem").map((li) => li.getAttribute("aria-label"))).toEqual([
      "Probe atlas-health",
      "Probe atlas-docs",
    ]);
    expect(cardValue("atlas-health", "Target URL")).toBe("https://atlas.invalid/health");
    expect(cardValue("atlas-health", "Expected status")).toBe("200");
    expect(cardValue("atlas-health", "Enabled")).toBe("yes");
    expect(cardValue("atlas-health", "Last checked")).toBe("2026-12-28T09:30:00+00:00");
    expect(cardValue("atlas-health", "Outcome")).toBe("down");
    expect(cardValue("atlas-health", "Status")).toBe("503");
    expect(cardValue("atlas-health", "Latency (ms)")).toBe("0");
    expect(cardValue("atlas-health", "Error class")).toBe("StatusMismatch");
    for (const label of ["Last checked", "Outcome", "Status", "Latency (ms)", "Error class"]) {
      expect(cardValue("atlas-docs", label), label).toBe("n/a");
    }
    expect(cardValue("atlas-docs", "Enabled")).toBe("no");
    // Plain text, never a link.
    expect(screen.queryByRole("link")).toBeNull();
  });

  it("adds a probe with POST /v1/ops/probes and reloads the list", async () => {
    const api = await renderPanel([
      { method: "POST", path: PROBES_PATH, response: { status: 201, body: { probe: atlasHealth } } },
      ...routes(),
    ]);
    const form = fillForm({
      slug: "atlas-api",
      name: "Atlas API",
      url: "https://api.atlas.invalid/ready",
      status: "204",
      enabled: false,
    });
    fireEvent.submit(form);

    expect(await within(form).findByRole("status")).toBeTruthy();
    const posts = api.requestLog.filter((r) => r.method === "POST");
    expect(posts.map((r) => r.path)).toEqual([PROBES_PATH]);
    expect(posts[0]?.body).toEqual({
      slug: "atlas-api",
      display_name: "Atlas API",
      target_url: "https://api.atlas.invalid/ready",
      expected_status: 204,
      enabled: false,
    });
    await waitFor(() => expect(probeLists(api)).toBe(2));
  });

  it("shows the mapped message for a 400 invalid_request on add", async () => {
    await renderPanel([
      { method: "POST", path: PROBES_PATH, response: { status: 400, body: { error: "invalid_request" } } },
      ...routes(),
    ]);
    const form = fillForm({
      slug: "atlas-api",
      name: "Atlas API",
      url: "https://api.atlas.invalid/ready",
      status: "200",
      enabled: true,
    });
    fireEvent.submit(form);
    expect((await within(form).findByRole("alert")).textContent).toContain(
      ERROR_MESSAGES.invalid_request,
    );
  });

  it("toggles with exactly the probe's own fields and enabled flipped", async () => {
    const api = await renderPanel([
      {
        method: "POST",
        path: PROBES_PATH,
        response: { status: 201, body: { probe: { ...atlasHealth, enabled: false } } },
      },
      ...routes(),
    ]);
    fireEvent.click(within(probeCard("atlas-health")).getByRole("button", { name: "Disable atlas-health" }));
    await waitFor(() => expect(probeLists(api)).toBe(2));
    fireEvent.click(within(probeCard("atlas-docs")).getByRole("button", { name: "Enable atlas-docs" }));
    await waitFor(() => expect(probeLists(api)).toBe(3));

    const posts = api.requestLog.filter((r) => r.method === "POST");
    expect(posts.map((r) => r.path)).toEqual([PROBES_PATH, PROBES_PATH]);
    expect(posts[0]?.body).toEqual({
      slug: "atlas-health",
      display_name: "Atlas health",
      target_url: "https://atlas.invalid/health",
      expected_status: 200,
      enabled: false,
    });
    expect(posts[1]?.body).toEqual({
      slug: "atlas-docs",
      display_name: "Atlas docs",
      target_url: "https://docs.atlas.invalid/ready",
      expected_status: 204,
      enabled: true,
    });
  });

  it("runs every probe with POST /v1/ops/probes/run and reloads", async () => {
    const api = await renderPanel([
      { method: "POST", path: "/v1/ops/probes/run", response: { body: { probes } } },
      ...routes(),
    ]);
    fireEvent.click(screen.getByRole("button", { name: "Run now" }));
    await waitFor(() => expect(probeLists(api)).toBe(2));
    const run = api.requestLog.find((r) => r.method === "POST");
    expect(run?.path).toBe("/v1/ops/probes/run");
    expect(run?.body).toBeNull();
  });

  it("asks Confirm / Keep before a delete: Keep sends nothing", async () => {
    const api = await renderPanel(routes());
    const card = probeCard("atlas-docs");
    fireEvent.click(within(card).getByRole("button", { name: "Delete atlas-docs" }));
    const confirm = within(card).getByRole("group", { name: "Delete probe atlas-docs?" });
    expect(document.activeElement).toBe(within(confirm).getByRole("button", { name: "Keep" }));
    expect(api.requestLog.filter((r) => r.method === "DELETE")).toEqual([]);

    fireEvent.click(within(confirm).getByRole("button", { name: "Keep" }));
    expect(within(card).queryByRole("group", { name: "Delete probe atlas-docs?" })).toBeNull();
    expect(document.activeElement).toBe(within(card).getByRole("button", { name: "Delete atlas-docs" }));
    expect(api.requestLog.filter((r) => r.method === "DELETE")).toEqual([]);
    expect(probeLists(api)).toBe(1);
  });

  it("deletes with DELETE /v1/ops/probes/{slug} after Confirm and reloads", async () => {
    const api = await renderPanel([
      { method: "DELETE", path: "/v1/ops/probes/atlas-docs", response: { body: { deleted: true } } },
      ...routes(),
    ]);
    confirmDelete("atlas-docs");
    // The card locks and then goes away: focus rests on the section heading, not the page.
    expect(document.activeElement).toBe(screen.getByRole("heading", { name: "Health probes" }));
    await waitFor(() => expect(probeLists(api)).toBe(2));
    const del = api.requestLog.filter((r) => r.method === "DELETE");
    expect(del.map((r) => r.path)).toEqual(["/v1/ops/probes/atlas-docs"]);
    expect(del[0]?.body).toBeNull();
  });

  const sources: { name: string; route: FakeRoute; trigger: () => void }[] = [
    {
      name: "add",
      route: { method: "POST", path: PROBES_PATH, response: probesDisabled },
      trigger: () =>
        fireEvent.submit(
          fillForm({ slug: "atlas-api", name: "Atlas API", url: "https://api.atlas.invalid/ready", status: "200", enabled: true }),
        ),
    },
    {
      name: "toggle",
      route: { method: "POST", path: PROBES_PATH, response: probesDisabled },
      trigger: () =>
        fireEvent.click(within(probeCard("atlas-health")).getByRole("button", { name: "Disable atlas-health" })),
    },
    {
      name: "run",
      route: { method: "POST", path: "/v1/ops/probes/run", response: probesDisabled },
      trigger: () => fireEvent.click(screen.getByRole("button", { name: "Run now" })),
    },
  ];

  it.each(sources)(
    "a 403 probes_disabled from $name shows the open-mode notice and turns off add, toggle and run, not delete",
    async ({ route, trigger }) => {
      const api = await renderPanel([
        route,
        { method: "DELETE", path: "/v1/ops/probes/atlas-health", response: { body: { deleted: true } } },
        ...routes(),
      ]);
      trigger();

      const panel = screen.getByRole("region", { name: "Health probes" });
      const notice = await within(panel).findByText(messageForCode("probes_disabled"), { exact: false });
      expect(notice.getAttribute("role")).toBe("status");
      await waitFor(() => expect(probeLists(api)).toBe(2));

      const form = screen.getByRole("form", { name: "Add probe" });
      expect(within(form).getByRole("button", { name: "Add probe" }).matches(":disabled")).toBe(true);
      expect(screen.getByRole("button", { name: "Run now" }).matches(":disabled")).toBe(true);
      expect(screen.getByRole("button", { name: "Disable atlas-health" }).matches(":disabled")).toBe(true);
      expect(screen.getByRole("button", { name: "Enable atlas-docs" }).matches(":disabled")).toBe(true);
      // No error alert: the notice is the answer.
      expect(within(panel).queryByRole("alert")).toBeNull();

      const deleteButton = screen.getByRole("button", { name: "Delete atlas-health" });
      expect(deleteButton.matches(":disabled")).toBe(false);
      confirmDelete("atlas-health");
      await waitFor(() => expect(calls(api)).toContain("DELETE /v1/ops/probes/atlas-health"));
      // Still off after the next action and reload.
      await waitFor(() => expect(probeLists(api)).toBe(3));
      expect(screen.getByRole("button", { name: "Run now" }).matches(":disabled")).toBe(true);
    },
  );
});

describe("Routing policy (variant a, AC-25(v))", () => {
  it("renders the three tables from GET /v1/ops/routing in the order sent", async () => {
    const api = await renderPanel(routes());
    await screen.findByRole("table", { name: "Model tiers" });
    expect(calls(api)).toContain(`GET ${ROUTING_PATH}`);

    expect(tableRows("Model tiers")).toEqual(
      routing.routing_tiers.map((t) => [t.runtime, t.tier, t.model_slug]),
    );
    expect(tableRows("Model tiers").slice(0, 5).map((r) => r[1])).toEqual([
      "cheap",
      "standard",
      "strong",
      "frontier",
      "escalated",
    ]);
    expect(tableRows("Role policies")).toHaveLength(12);
    expect(tableRows("Role policies")).toEqual(
      routing.role_policies.map((r) => [
        r.role_key,
        r.default_tier,
        r.fresh_context_required ? "yes" : "no",
        r.floor_tier,
      ]),
    );
    expect(tableRows("Escalation rungs")).toEqual(
      routing.escalation_rungs.map((r) => [r.runtime, String(r.bounce_no), r.target_tier]),
    );
    // Read-only: no controls inside the routing panel.
    const panel = screen.getByRole("region", { name: "Routing policy" });
    expect(within(panel).queryAllByRole("button")).toHaveLength(0);
    expect(within(panel).queryAllByRole("textbox")).toHaveLength(0);
  });

  it("never re-sorts: a scrambled response renders scrambled", async () => {
    const scrambled: RoutingPolicy = {
      routing_tiers: [...routing.routing_tiers].reverse(),
      role_policies: [...routing.role_policies].reverse(),
      escalation_rungs: [...routing.escalation_rungs].reverse(),
    };
    await renderPanel(routes({ routing: scrambled }));
    await screen.findByRole("table", { name: "Model tiers" });
    expect(tableRows("Model tiers").map((r) => r[2])).toEqual(
      scrambled.routing_tiers.map((t) => t.model_slug),
    );
    expect(tableRows("Role policies").map((r) => r[0])).toEqual(
      scrambled.role_policies.map((r) => r.role_key),
    );
    expect(tableRows("Escalation rungs").map((r) => `${r[0]}:${r[1]}`)).toEqual(
      scrambled.escalation_rungs.map((r) => `${r.runtime}:${r.bounce_no}`),
    );
  });

  it("shows an empty row per table when the policy lists nothing", async () => {
    await renderPanel(routes({ routing: { routing_tiers: [], role_policies: [], escalation_rungs: [] } }));
    for (const caption of ["Model tiers", "Role policies", "Escalation rungs"]) {
      const table = await screen.findByRole("table", { name: caption });
      expect(within(table).getByText("None configured")).toBeTruthy();
    }
  });

  it("shows an error with a retry when the route fails", async () => {
    const api = installFakeApi([
      { method: "GET", path: ROUTING_PATH, response: { status: 500, body: { error: "internal" } } },
      ...routes(),
    ]);
    render(<OpsPanel />);
    const panel = screen.getByRole("region", { name: "Routing policy" });
    expect((await within(panel).findByRole("alert")).textContent).toContain(ERROR_MESSAGES.internal);
    fireEvent.click(within(panel).getByRole("button", { name: "Retry routing policy" }));
    await waitFor(() =>
      expect(calls(api).filter((c) => c === `GET ${ROUTING_PATH}`).length).toBeGreaterThan(1),
    );
  });

  it("shows skeletons while the probes and the policy load", async () => {
    installFakeApi([
      { method: "GET", path: "/v1/ops/telemetry", response: { body: telemetry } },
      { method: "GET", path: PROBES_PATH, raw: () => new Promise<Response>(() => undefined) },
      { method: "GET", path: ROUTING_PATH, raw: () => new Promise<Response>(() => undefined) },
    ]);
    render(<OpsPanel />);
    expect(screen.getByRole("group", { name: "Loading probes" })).toBeTruthy();
    expect(screen.getByRole("group", { name: "Loading routing policy" })).toBeTruthy();
  });
});

describe("Console Zone 4", () => {
  it("mounts the ops panel in Zone 4", async () => {
    installFakeApi([
      { method: "GET", path: "/v1/ops/telemetry", response: { body: telemetry } },
      { method: "GET", path: "/v1/projects", response: { body: projects } },
      ...routes().slice(1),
      ...emptyZone2Routes(),
    ]);
    render(<Console voiceAgentId={null} />);
    const zone4 = screen.getByRole("region", { name: "Zone 4: Ops" });
    expect(await within(zone4).findByRole("list", { name: "Probes" })).toBeTruthy();
    expect(within(zone4).getByRole("region", { name: "Host telemetry" })).toBeTruthy();
    expect(await within(zone4).findByRole("table", { name: "Model tiers" })).toBeTruthy();
  });
});

describe("Probe write coordination and refusals", () => {
  it("holds every write while a form save or its reload is pending, then toggles fresh fields", async () => {
    const moved = { ...atlasHealth, target_url: "https://moved.atlas.invalid/health" };
    let releaseReload: () => void = () => undefined;
    let lists = 0;
    const json = (body: unknown) =>
      new Response(JSON.stringify(body), { status: 200, headers: { "content-type": "application/json" } });
    let releaseSave: () => void = () => undefined;
    let saves = 0;
    const api = await renderPanel([
      {
        method: "POST",
        path: PROBES_PATH,
        raw: () => {
          saves += 1;
          if (saves > 1) {
            return json({ probe: { ...moved, enabled: false } });
          }
          return new Promise<Response>((resolve) => {
            releaseSave = () => resolve(json({ probe: moved }));
          });
        },
      },
      {
        method: "GET",
        path: PROBES_PATH,
        raw: () => {
          lists += 1;
          if (lists === 1) {
            return json({ probes });
          }
          if (lists === 2) {
            return new Promise<Response>((resolve) => {
              releaseReload = () => resolve(json({ probes: [moved, probes[1]] }));
            });
          }
          return json({ probes: [{ ...moved, enabled: false }, probes[1]] });
        },
      },
      ...routes().filter((r) => r.path !== PROBES_PATH),
    ]);
    const toggleButton = () => screen.getByRole("button", { name: "Disable atlas-health" });
    const disabled = (el: HTMLElement) => el.matches(":disabled");

    fireEvent.submit(
      fillForm({ slug: "atlas-health", name: "Atlas health", url: moved.target_url, status: "200", enabled: true }),
    );
    // Save in flight: no card write can start.
    await waitFor(() => expect(disabled(toggleButton())).toBe(true));
    expect(disabled(screen.getByRole("button", { name: "Run now" }))).toBe(true);
    expect(disabled(screen.getByRole("button", { name: "Delete atlas-health" }))).toBe(true);
    fireEvent.click(toggleButton());

    releaseSave();
    // Saved, reload not landed: the card still holds the old URL, so it stays locked.
    await waitFor(() => expect(lists).toBe(2));
    expect(disabled(toggleButton())).toBe(true);
    expect(disabled(within(screen.getByRole("form", { name: "Add probe" })).getByRole("button", { name: "Add probe" }))).toBe(true);
    fireEvent.click(toggleButton());

    releaseReload();
    await waitFor(() => expect(disabled(toggleButton())).toBe(false));
    expect(cardValue("atlas-health", "Target URL")).toBe(moved.target_url);
    fireEvent.click(toggleButton());
    await waitFor(() => expect(lists).toBe(3));

    const posts = api.requestLog.filter((r) => r.method === "POST");
    expect(posts).toHaveLength(2);
    expect(posts[1]?.body).toEqual({
      slug: "atlas-health",
      display_name: "Atlas health",
      target_url: moved.target_url,
      expected_status: 200,
      enabled: false,
    });
  });

  it("a 403 with another code shows an error and leaves add, toggle and run enabled", async () => {
    const api = await renderPanel([
      { method: "POST", path: "/v1/ops/probes/run", response: { status: 403, body: { error: "forbidden" } } },
      ...routes(),
    ]);
    fireEvent.click(screen.getByRole("button", { name: "Run now" }));
    const panel = screen.getByRole("region", { name: "Health probes" });
    expect(await within(panel).findByRole("alert")).toBeTruthy();
    await waitFor(() => expect(probeLists(api)).toBe(2));
    await waitFor(() =>
      expect(screen.getByRole("button", { name: "Run now" }).matches(":disabled")).toBe(false),
    );
    expect(within(panel).queryByText(messageForCode("probes_disabled"), { exact: false })).toBeNull();
    expect(screen.getByRole("button", { name: "Disable atlas-health" }).matches(":disabled")).toBe(false);
    const form = screen.getByRole("form", { name: "Add probe" });
    expect(within(form).getByRole("button", { name: "Add probe" }).matches(":disabled")).toBe(false);
  });

  it("a 422 on add shows its field lines", async () => {
    await renderPanel([
      {
        method: "POST",
        path: PROBES_PATH,
        response: {
          status: 422,
          body: {
            error: "invalid_request",
            fields: [{ loc: ["body", "expected_status"], msg: "Input should be less than or equal to 599" }],
          },
        },
      },
      ...routes(),
    ]);
    const form = fillForm({
      slug: "atlas-api",
      name: "Atlas API",
      url: "https://api.atlas.invalid/ready",
      status: "200",
      enabled: true,
    });
    fireEvent.submit(form);
    const alert = await within(form).findByRole("alert");
    expect(alert.textContent).toContain(ERROR_MESSAGES.invalid_request);
    expect(within(alert).getByText("body.expected_status: Input should be less than or equal to 599")).toBeTruthy();
  });
});

const jsonReply = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });

/** A probe list route whose n-th answer comes from `answer(n)` (1-based). */
function listRoute(answer: (n: number) => Response | Promise<Response>): FakeRoute {
  let n = 0;
  return {
    method: "GET",
    path: PROBES_PATH,
    raw: () => {
      n += 1;
      return answer(n);
    },
  };
}

describe("Probe write lock, reload failures and token waits", () => {
  it("refuses a form save while a card write or its reload is pending, and marks only the busy control", async () => {
    let releaseToggle: () => void = () => undefined;
    let releaseReload: () => void = () => undefined;
    let lists = 0;
    const api = await renderPanel([
      {
        method: "POST",
        path: PROBES_PATH,
        raw: () =>
          new Promise<Response>((resolve) => {
            releaseToggle = () => resolve(jsonReply({ probe: { ...atlasHealth, enabled: false } }));
          }),
      },
      listRoute((n) => {
        lists = n;
        if (n === 2) {
          return new Promise<Response>((resolve) => {
            releaseReload = () => resolve(jsonReply({ probes }));
          });
        }
        return jsonReply({ probes });
      }),
      ...routes().filter((r) => r.path !== PROBES_PATH),
    ]);
    const posts = () => api.requestLog.filter((r) => r.method === "POST").length;
    const form = fillForm({
      slug: "atlas-api",
      name: "Atlas API",
      url: "https://api.atlas.invalid/ready",
      status: "200",
      enabled: true,
    });

    fireEvent.click(screen.getByRole("button", { name: "Disable atlas-health" }));
    await waitFor(() => expect(posts()).toBe(1));
    // Only the toggle that runs is busy.
    expect(screen.getByRole("button", { name: "Disable atlas-health" }).getAttribute("aria-busy")).toBe("true");
    expect(screen.getByRole("button", { name: "Delete atlas-health" }).getAttribute("aria-busy")).toBe("false");
    expect(screen.getByRole("button", { name: "Enable atlas-docs" }).getAttribute("aria-busy")).toBe("false");
    expect(screen.getByRole("button", { name: "Delete atlas-docs" }).getAttribute("aria-busy")).toBe("false");
    expect(screen.getByRole("button", { name: "Run now" }).getAttribute("aria-busy")).toBe("false");

    // A submit event reaches the form's handler even with its controls disabled: claim() refuses.
    fireEvent.submit(form);
    expect(posts()).toBe(1);

    releaseToggle();
    await waitFor(() => expect(lists).toBe(2));
    // Written, reload pending: still refused.
    fireEvent.submit(form);
    expect(posts()).toBe(1);

    releaseReload();
    await waitFor(() =>
      expect(screen.getByRole("button", { name: "Disable atlas-health" }).matches(":disabled")).toBe(false),
    );
    expect(posts()).toBe(1);
  });

  it("a failed reload after a write releases the lock but keeps the toggles off until Retry", async () => {
    const api = await renderPanel([
      { method: "DELETE", path: "/v1/ops/probes/atlas-docs", response: { body: { deleted: true } } },
      listRoute((n) => (n === 2 ? jsonReply({ error: "internal" }, 500) : jsonReply({ probes }))),
      ...routes().filter((r) => r.path !== PROBES_PATH),
    ]);
    confirmDelete("atlas-docs");

    const panel = screen.getByRole("region", { name: "Health probes" });
    const alert = await within(panel).findByRole("alert");
    expect(alert.textContent).toContain("Could not reload probes.");
    expect(alert.textContent).toContain(ERROR_MESSAGES.internal);
    for (const name of ["Run now", "Delete atlas-health", "Delete atlas-docs"]) {
      expect(screen.getByRole("button", { name }).matches(":disabled"), name).toBe(false);
    }
    // Toggles send the card's fields back, so they wait for fresh ones.
    for (const name of ["Disable atlas-health", "Enable atlas-docs"]) {
      expect(screen.getByRole("button", { name }).matches(":disabled"), name).toBe(true);
    }
    const form = screen.getByRole("form", { name: "Add probe" });
    expect(within(form).getByRole("button", { name: "Add probe" }).matches(":disabled")).toBe(false);

    fireEvent.click(within(alert).getByRole("button", { name: "Retry probes" }));
    await waitFor(() => expect(probeLists(api)).toBe(3));
    await waitFor(() => expect(within(panel).queryByRole("alert")).toBeNull());
    expect(screen.getByRole("button", { name: "Disable atlas-health" }).matches(":disabled")).toBe(false);
  });

  it("a toggle cannot revert a save whose reload failed", async () => {
    const moved = { ...atlasHealth, target_url: "https://moved.atlas.invalid/health" };
    const api = await renderPanel([
      { method: "POST", path: PROBES_PATH, response: { status: 201, body: { probe: moved } } },
      listRoute((n) => {
        if (n === 2) {
          return jsonReply({ error: "internal" }, 500);
        }
        return jsonReply({ probes: n === 1 ? probes : [moved, probes[1]] });
      }),
      ...routes().filter((r) => r.path !== PROBES_PATH),
    ]);
    fireEvent.submit(
      fillForm({ slug: "atlas-health", name: "Atlas health", url: moved.target_url, status: "200", enabled: true }),
    );
    const panel = screen.getByRole("region", { name: "Health probes" });
    expect((await within(panel).findByRole("alert")).textContent).toContain("Could not reload probes.");
    // The card still shows the pre-save URL; its toggle must not send it back.
    expect(cardValue("atlas-health", "Target URL")).toBe(atlasHealth.target_url);
    const toggleButton = screen.getByRole("button", { name: "Disable atlas-health" });
    expect(toggleButton.matches(":disabled")).toBe(true);
    fireEvent.click(toggleButton);
    expect(api.requestLog.filter((r) => r.method === "POST")).toHaveLength(1);

    fireEvent.click(within(panel).getByRole("button", { name: "Retry probes" }));
    await waitFor(() => expect(cardValue("atlas-health", "Target URL")).toBe(moved.target_url));
    expect(screen.getByRole("button", { name: "Disable atlas-health" }).matches(":disabled")).toBe(false);
  });

  it("the probe list waits on a 401 and loads once a token is saved", async () => {
    await renderPanel([
      listRoute((n) => (n === 1 ? jsonReply({ error: "unauthorized" }, 401) : jsonReply({ probes }))),
      ...routes().filter((r) => r.path !== PROBES_PATH),
    ]);
    expect(await screen.findByText("Waiting for a bearer token to load probes.")).toBeTruthy();
    expect(screen.queryByRole("list", { name: "Probes" })).toBeNull();
    tokenStore.set("ops-test-token");
    expect(await screen.findByRole("list", { name: "Probes" })).toBeTruthy();
    expect(screen.queryByText("Waiting for a bearer token to load probes.")).toBeNull();
  });

  it("the routing panel waits on a 401 and loads once a token is saved", async () => {
    let n = 0;
    installFakeApi([
      {
        method: "GET",
        path: ROUTING_PATH,
        raw: () => {
          n += 1;
          return n === 1 ? jsonReply({ error: "unauthorized" }, 401) : jsonReply(routing);
        },
      },
      ...routes().filter((r) => r.path !== ROUTING_PATH),
    ]);
    render(<OpsPanel />);
    expect(await screen.findByText("Waiting for a bearer token to load the routing policy.")).toBeTruthy();
    expect(screen.queryByRole("table", { name: "Model tiers" })).toBeNull();
    tokenStore.set("ops-test-token");
    expect(await screen.findByRole("table", { name: "Model tiers" })).toBeTruthy();
    expect(screen.queryByText("Waiting for a bearer token to load the routing policy.")).toBeNull();
  });
});

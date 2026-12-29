import { render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it } from "vitest";
import { installFakeApi } from "../../../../tests/fakeApi";
import telemetryFixture from "../../../../tests/fixtures/telemetry.json";
import { tokenStore } from "../../../lib/auth/token";
import { TelemetryBar } from "../TelemetryBar";

// Distinct values everywhere, so a swapped field or a sum cannot pass by coincidence.
const telemetry = {
  ...telemetryFixture,
  queue: { pending_jobs: 2, active_leases: 7, open_checkpoints: 3, open_spawns: 5 },
};

function valueOf(label: string): string | null {
  const term = screen.getByText(label, { selector: "dt" });
  return term.nextElementSibling?.textContent ?? null;
}

beforeEach(() => {
  tokenStore.clear();
});

describe("TelemetryBar", () => {
  it("shows each queue and 24 h counter exactly as the API sent it", async () => {
    installFakeApi([{ method: "GET", path: "/v1/ops/telemetry", response: { body: telemetry } }]);
    render(<TelemetryBar />);

    await screen.findByText("Active workers");
    expect(valueOf("Active workers")).toBe("7");
    expect(valueOf("Open spawns")).toBe("5");
    expect(valueOf("Open gates")).toBe("3");
    expect(screen.getByText("last 24 h")).toBeTruthy();
    expect(valueOf("Turns")).toBe("140");
    expect(valueOf("Input tokens")).toBe("52000");
    expect(valueOf("Cache create tokens")).toBe("18000");
    expect(valueOf("Cache read tokens")).toBe("910000");
    expect(valueOf("Output tokens")).toBe("21000");
    expect(valueOf("Advisor tokens")).toBe("0");
    // Nine values, all verbatim: no total or other derived figure.
    expect(screen.getAllByRole("definition").map((dd) => dd.textContent)).toEqual([
      "7",
      "5",
      "3",
      "140",
      "52000",
      "18000",
      "910000",
      "21000",
      "0",
    ]);
  });

  it("is busy while the first load is in flight", async () => {
    let release: (response: Response) => void = () => undefined;
    installFakeApi([
      {
        method: "GET",
        path: "/v1/ops/telemetry",
        raw: () =>
          new Promise<Response>((resolve) => {
            release = resolve;
          }),
      },
    ]);
    render(<TelemetryBar />);

    const busy = screen.getByRole("group", { name: "Loading telemetry" });
    expect(busy.getAttribute("aria-busy")).toBe("true");

    release(new Response(JSON.stringify(telemetry), { status: 200 }));
    await screen.findByText("Active workers");
    expect(screen.queryByRole("group", { name: "Loading telemetry" })).toBeNull();
  });

  it("shows the mapped message when the API fails", async () => {
    installFakeApi([
      {
        method: "GET",
        path: "/v1/ops/telemetry",
        response: { status: 503, body: { error: "storage_unavailable" } },
      },
    ]);
    render(<TelemetryBar />);

    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toContain("The API cannot reach its database right now.");
    expect(screen.queryByText("Active workers")).toBeNull();
  });
});

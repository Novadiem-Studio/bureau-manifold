import { render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it } from "vitest";
import { installFakeApi } from "../../../tests/fakeApi";
import { emptyZone2Routes } from "../../../tests/zone2Routes";
import projects from "../../../tests/fixtures/projects.json";
import telemetry from "../../../tests/fixtures/telemetry.json";
import { tokenStore } from "../../lib/auth/token";
import { Console } from "../Console";

beforeEach(() => {
  tokenStore.clear();
});

describe("Console", () => {
  it("mounts the telemetry bar and the New Build form in Zone 1", async () => {
    installFakeApi([
      { method: "GET", path: "/v1/ops/telemetry", response: { body: telemetry } },
      { method: "GET", path: "/v1/projects", response: { body: projects } },
      ...emptyZone2Routes(),
    ]);
    render(<Console voiceAgentId={null} />);

    const zone1 = screen.getByRole("region", { name: "Zone 1: Telemetry and dispatch" });
    expect(await screen.findByRole("region", { name: "Telemetry" })).toBeTruthy();
    expect(await screen.findByRole("form", { name: "New Build" })).toBeTruthy();
    expect(zone1.contains(screen.getByRole("region", { name: "Telemetry" }))).toBe(true);
    expect(zone1.contains(screen.getByRole("form", { name: "New Build" }))).toBe(true);
  });

  it("holds the four zones in one main landmark, with the header outside it", async () => {
    installFakeApi([
      { method: "GET", path: "/v1/ops/telemetry", response: { body: telemetry } },
      { method: "GET", path: "/v1/projects", response: { body: projects } },
      ...emptyZone2Routes(),
    ]);
    render(<Console voiceAgentId={null} />);
    await screen.findByRole("form", { name: "New Build" });

    const main = screen.getByRole("main");
    for (const name of [
      "Zone 1: Telemetry and dispatch",
      "Zone 2: Inbox and board",
      "Zone 3: Run workspace",
      "Zone 4: Ops",
    ]) {
      expect(main.contains(screen.getByRole("region", { name }))).toBe(true);
    }
    expect(main.contains(screen.getByRole("heading", { level: 1 }))).toBe(false);
  });
});

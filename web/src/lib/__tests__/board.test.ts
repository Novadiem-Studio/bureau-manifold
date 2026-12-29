import { describe, expect, it } from "vitest";
import type { RunStatus } from "../api/types";
import { boardColumn, canResumeInterview } from "../board";

describe("boardColumn (AC-11)", () => {
  const cases: [RunStatus, string, ReturnType<typeof boardColumn>][] = [
    ["queued", "queued", { column: "queued", badge: null }],
    ["awaiting_human", "interview", { column: "queued", badge: null }],
    ["running", "build", { column: "running", badge: null }],
    ["awaiting_human", "spec_ratification", { column: "awaiting", badge: null }],
    ["awaiting_human", "build", { column: "awaiting", badge: null }],
    ["paused", "build", { column: "awaiting", badge: "paused" }],
    ["complete", "done", { column: "awaiting", badge: "complete" }],
    ["failed", "build", { column: "awaiting", badge: "failed" }],
    ["cancelled", "interview", { column: "awaiting", badge: "cancelled" }],
  ];

  it.each(cases)("puts %s in phase %s where the table says", (status, phase, expected) => {
    expect(boardColumn({ status, phase })).toEqual(expected);
  });

  it("covers every status", () => {
    const statuses = new Set(cases.map(([status]) => status));
    expect([...statuses].sort()).toEqual(
      ["awaiting_human", "cancelled", "complete", "failed", "paused", "queued", "running"],
    );
  });

  it("offers a resume only to an awaiting-human run in the interview phase", () => {
    expect(canResumeInterview({ status: "awaiting_human", phase: "interview" })).toBe(true);
    expect(canResumeInterview({ status: "awaiting_human", phase: "spec_ratification" })).toBe(false);
    expect(canResumeInterview({ status: "queued", phase: "interview" })).toBe(false);
    expect(canResumeInterview({ status: "cancelled", phase: "interview" })).toBe(false);
  });
});

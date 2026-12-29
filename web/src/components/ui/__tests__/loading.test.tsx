import { act, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { LOADER_DELAY_MS } from "../../../lib/config";
import { DelayedLoader } from "../DelayedLoader";
import { Skeleton } from "../Skeleton";

describe("DelayedLoader", () => {
  beforeEach(() => {
    vi.useFakeTimers();
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  it("shows nothing before LOADER_DELAY_MS, then a status loader", () => {
    render(<DelayedLoader label="Loading runs" />);
    expect(screen.queryByRole("status")).toBeNull();

    act(() => {
      vi.advanceTimersByTime(LOADER_DELAY_MS - 1);
    });
    expect(screen.queryByRole("status")).toBeNull();

    act(() => {
      vi.advanceTimersByTime(1);
    });
    expect(screen.getByRole("status").textContent).toContain("Loading runs");
  });
});

describe("Skeleton", () => {
  it("hides its bars from assistive tech and marks its container busy", () => {
    render(<Skeleton label="Loading board" lines={2} />);

    const container = screen.getByRole("group", { name: "Loading board" });
    expect(container.getAttribute("aria-busy")).toBe("true");
    const bars = screen.getAllByTestId("skeleton-bar");
    expect(bars).toHaveLength(2);
    for (const bar of bars) {
      expect(bar.getAttribute("aria-hidden")).toBe("true");
    }
  });
});

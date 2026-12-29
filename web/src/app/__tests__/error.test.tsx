import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import ErrorPage from "../error";

describe("error boundary fallback", () => {
  it("renders an alert with a Try again button that calls reset", () => {
    const reset = vi.fn();
    render(<ErrorPage error={new Error("render failed")} reset={reset} />);

    expect(screen.getByRole("alert")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(reset).toHaveBeenCalledTimes(1);
  });
});

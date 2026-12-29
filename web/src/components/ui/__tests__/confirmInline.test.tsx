import { act, fireEvent, render, screen } from "@testing-library/react";
import { StrictMode, useRef, useState, type ReactNode } from "react";
import { describe, expect, it, vi } from "vitest";
import { ConfirmInline } from "../ConfirmInline";

function Harness({ onConfirm }: { onConfirm: () => void }) {
  const [armed, setArmed] = useState(false);
  const trigger = useRef<HTMLButtonElement>(null);
  return (
    <div>
      <button ref={trigger} type="button" onClick={() => setArmed(true)}>
        Delete thing
      </button>
      {armed && (
        <ConfirmInline
          prompt="Delete thing?"
          onConfirm={() => {
            setArmed(false);
            onConfirm();
          }}
          onKeep={() => setArmed(false)}
          returnFocusTo={() => trigger.current}
        />
      )}
    </div>
  );
}

const modes = [
  { name: "plain", wrap: (node: ReactNode) => node },
  { name: "StrictMode", wrap: (node: ReactNode) => <StrictMode>{node}</StrictMode> },
];

describe("ConfirmInline", () => {
  // fireEvent.click does not focus the button, as a mouse click in Safari or Firefox does not:
  // focus sits on the page when the confirm step mounts, and Keep must still find the trigger.
  it.each(modes)("moves focus to Keep, and Keep hands it back to the trigger after a mouse click ($name)", async ({ wrap }) => {
    const onConfirm = vi.fn();
    render(wrap(<Harness onConfirm={onConfirm} />));
    const trigger = screen.getByRole("button", { name: "Delete thing" });
    expect(document.activeElement).toBe(document.body);
    await act(async () => {
      fireEvent.click(trigger);
    });
    expect(document.activeElement).toBe(screen.getByRole("button", { name: "Keep" }));

    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Keep" }));
    });
    expect(screen.queryByRole("group", { name: "Delete thing?" })).toBeNull();
    expect(document.activeElement).toBe(trigger);
    expect(onConfirm).not.toHaveBeenCalled();
  });

  it("calls onConfirm only from Confirm", async () => {
    const onConfirm = vi.fn();
    render(<Harness onConfirm={onConfirm} />);
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Delete thing" }));
    });
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Confirm" }));
    });
    expect(onConfirm).toHaveBeenCalledTimes(1);
  });
});

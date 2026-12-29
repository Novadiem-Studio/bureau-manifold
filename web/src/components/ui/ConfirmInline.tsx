"use client";

import { useEffect, useId, useRef } from "react";

interface ConfirmInlineProps {
  // The question, naming what Confirm does, e.g. "Delete probe atlas-docs?".
  prompt: string;
  onConfirm: () => void;
  // Keep sends nothing: the caller only disarms.
  onKeep: () => void;
  // The button that armed this step; Keep focuses it again. Passed explicitly because after a
  // mouse click some browsers (Safari, Firefox) leave focus on the page, not on the button.
  returnFocusTo: () => HTMLElement | null;
  confirmDisabled?: boolean;
}

/**
 * The second step before an action that cannot be taken back. Focus moves to Keep, the safe
 * choice, when it appears; Keep hands focus back to the trigger. Where focus goes after Confirm
 * is the caller's call, since the trigger is disabled or gone by then.
 */
export function ConfirmInline({
  prompt,
  onConfirm,
  onKeep,
  returnFocusTo,
  confirmDisabled = false,
}: ConfirmInlineProps) {
  const promptId = useId();
  const keepRef = useRef<HTMLButtonElement>(null);

  useEffect(() => {
    keepRef.current?.focus();
  }, []);

  const keep = () => {
    onKeep();
    const target = returnFocusTo();
    if (target !== null && target.isConnected) {
      target.focus();
    }
  };

  return (
    <div
      role="group"
      aria-labelledby={promptId}
      className="flex flex-wrap items-center gap-2 rounded-md border border-danger p-2"
    >
      <p id={promptId} className="text-sm text-ink">
        {prompt}
      </p>
      <button
        type="button"
        disabled={confirmDisabled}
        onClick={onConfirm}
        className="rounded-md border border-danger px-3 py-1 text-sm font-medium text-danger disabled:opacity-50"
      >
        Confirm
      </button>
      <button
        ref={keepRef}
        type="button"
        onClick={keep}
        className="rounded-md border border-line px-3 py-1 text-sm text-ink"
      >
        Keep
      </button>
    </div>
  );
}

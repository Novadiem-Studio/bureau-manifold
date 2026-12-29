"use client";

import { useRef, useState } from "react";
import { ApiError } from "../../lib/api/client";
import { decideCheckpoint } from "../../lib/api/endpoints";
import type { Checkpoint } from "../../lib/api/types";
import {
  isDestructiveOption,
  isPrimaryOption,
  optionLabel,
  sortedOptions,
} from "../../lib/checkpoints";
import { describeError } from "../../lib/errors";
import { ConfirmInline } from "../ui/ConfirmInline";

export interface DecideResult {
  checkpoint: Checkpoint;
  applied: boolean;
}

interface OptionButtonsProps {
  checkpoint: Checkpoint;
  /**
   * Called after every decide the API answered 200, applied or not. `result.applied === false`
   * means someone else decided first: this component already shows "Already decided", and the
   * caller must not treat the option as the operator's own decision.
   */
  onDecided: (optionKey: string, result: DecideResult) => void;
  // Offered next to a 409 or an "Already decided" reply, so the caller can reload the checkpoint.
  onRefresh?: () => void;
}

type DecideState =
  | { status: "idle" }
  | { status: "pending"; optionKey: string }
  | { status: "done"; applied: boolean }
  | { status: "error"; message: string; details: string[]; stale: boolean };

const optionBase = "rounded-md border px-3 py-2 text-sm font-medium disabled:opacity-50";
const optionStyle = (optionKey: string): string => {
  if (isDestructiveOption(optionKey)) {
    return `${optionBase} border-danger bg-panel-raised text-danger`;
  }
  if (isPrimaryOption(optionKey)) {
    return `${optionBase} border-accent bg-accent text-canvas`;
  }
  return `${optionBase} border-line bg-panel-raised text-ink`;
};

/**
 * One button per option the checkpoint carries; each click sends one decide. A destructive
 * option (Cancel run) asks Confirm / Keep first, and only Confirm sends.
 */
export function OptionButtons({ checkpoint, onDecided, onRefresh }: OptionButtonsProps) {
  const [state, setState] = useState<DecideState>({ status: "idle" });
  // The destructive option waiting on Confirm / Keep, if any.
  const [armed, setArmed] = useState<string | null>(null);
  // State alone can let a second click through before React re-renders the disabled buttons.
  const inFlight = useRef(false);
  // Each option's button, so Keep can focus the one that armed the confirm step.
  const buttons = useRef(new Map<string, HTMLButtonElement>());
  // After Confirm the options lock and the confirm step goes away: focus lands on the group.
  const groupRef = useRef<HTMLDivElement>(null);

  const decide = (optionKey: string) => {
    if (inFlight.current) {
      return;
    }
    inFlight.current = true;
    setState({ status: "pending", optionKey });
    decideCheckpoint(checkpoint.id, optionKey).then(
      (result) => {
        // Stays locked after a reply: the checkpoint is decided either way.
        setState({ status: "done", applied: result.applied });
        onDecided(optionKey, result);
      },
      (err: unknown) => {
        inFlight.current = false;
        const stale = err instanceof ApiError && err.status === 409;
        setState({ status: "error", stale, ...describeError(err) });
      },
    );
  };

  const choose = (optionKey: string) => {
    if (isDestructiveOption(optionKey)) {
      setArmed(optionKey);
      return;
    }
    setArmed(null);
    decide(optionKey);
  };

  const pending = state.status === "pending";
  const locked = pending || state.status === "done";
  const options = sortedOptions(checkpoint.options);
  const armedOption = armed === null ? undefined : options.find((o) => o.option_key === armed);
  const offerRefresh =
    onRefresh !== undefined &&
    ((state.status === "done" && !state.applied) || (state.status === "error" && state.stale));

  return (
    <div className="flex flex-col gap-2">
      <div
        ref={groupRef}
        role="group"
        aria-label="Decision"
        tabIndex={-1}
        className="flex flex-wrap gap-2"
      >
        {options.map((option) => (
          <button
            key={option.option_key}
            ref={(el) => {
              if (el === null) {
                buttons.current.delete(option.option_key);
              } else {
                buttons.current.set(option.option_key, el);
              }
            }}
            type="button"
            disabled={locked}
            // Busy marks the one choice going out; the rest are only disabled.
            aria-busy={pending && state.optionKey === option.option_key}
            onClick={() => choose(option.option_key)}
            className={optionStyle(option.option_key)}
          >
            {optionLabel(checkpoint.kind, option)}
          </button>
        ))}
      </div>
      {armedOption !== undefined && !locked && (
        <ConfirmInline
          prompt={`${optionLabel(checkpoint.kind, armedOption)}? This cannot be undone.`}
          onConfirm={() => {
            setArmed(null);
            decide(armedOption.option_key);
            groupRef.current?.focus();
          }}
          onKeep={() => setArmed(null)}
          returnFocusTo={() => buttons.current.get(armedOption.option_key) ?? null}
        />
      )}
      {state.status === "done" && !state.applied && (
        <p role="status" className="text-warn">
          Already decided
        </p>
      )}
      {state.status === "error" && (
        <div role="alert" className="text-danger">
          <p>{state.message}</p>
          {state.details.length > 0 && (
            <ul className="list-disc pl-5">
              {state.details.map((line) => (
                <li key={line}>{line}</li>
              ))}
            </ul>
          )}
        </div>
      )}
      {offerRefresh && (
        <button
          type="button"
          onClick={onRefresh}
          className="self-start rounded-md border border-line px-3 py-1 text-sm text-ink"
        >
          Refresh
        </button>
      )}
    </div>
  );
}

// Checkpoint option display. Pure: the options themselves always come from the API.
import type { Checkpoint, CheckpointOption } from "./api/types";

// The ratification screen's two calls to action. Only `grill` checkpoints rename options; any
// other key or kind shows the API's own label.
const GRILL_LABELS: Readonly<Record<string, string>> = {
  approve: "Ratify Spec & Start Build",
  revise: "Request Edits",
};

export function optionLabel(kind: Checkpoint["kind"], option: CheckpointOption): string {
  if (kind === "grill") {
    // Own keys only: a key such as "constructor" must not pick up an Object.prototype member.
    return Object.hasOwn(GRILL_LABELS, option.option_key)
      ? GRILL_LABELS[option.option_key]!
      : option.label;
  }
  return option.label;
}

/** The options in `ordinal` order, as a new array. */
export function sortedOptions(options: readonly CheckpointOption[]): CheckpointOption[] {
  return [...options].sort((a, b) => a.ordinal - b.ordinal);
}

// Option keys that end the run and discard its work (the worker removes the run's worktree and
// marks it cancelled), so the UI asks once more before sending. `cancel` is the worker's "Cancel
// run", the design checkpoint's "Cancel the run" and a fork's "Cancel the run". No other key the API
// emits (approve, hold, retry, revise, accept, keep, shift) ends or discards a run.
const DESTRUCTIVE_KEYS: ReadonlySet<string> = new Set(["cancel"]);

/** True when deciding this option ends the run, so it gets a danger style and a confirm step. */
export function isDestructiveOption(optionKey: string): boolean {
  return DESTRUCTIVE_KEYS.has(optionKey);
}

/**
 * True for the option drawn as the filled primary button: `approve` (the grill checkpoint's
 * "Ratify" included). Chosen by key, never by position, so a reordered list cannot fill Cancel.
 */
export function isPrimaryOption(optionKey: string): boolean {
  return optionKey === "approve";
}

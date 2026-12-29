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

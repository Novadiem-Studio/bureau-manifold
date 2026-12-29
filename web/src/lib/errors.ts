// Operator-facing text for API error codes (src/bureau/exceptions.py), plus the client's own.
import { ApiError, BAD_RESPONSE_CODE, HTTP_ERROR_CODE, NETWORK_ERROR_CODE } from "./api/client";
import type { ValidationErrorField } from "./api/types";

export const ERROR_MESSAGES: Readonly<Record<string, string>> = {
  internal: "The API hit an internal error.",
  not_found: "That item no longer exists.",
  conflict: "That change conflicts with the current state. Refresh and try again.",
  invalid_request: "The API refused the request as invalid.",
  unauthorized: "Your bearer token is missing or has expired.",
  probes_disabled: "Probe fetches are disabled while the API runs in open mode.",
  wrong_phase: "The run is not in a phase that allows this action.",
  duplicate_delivery: "That delivery was already applied.",
  spec_incomplete: "The spec still has missing slots.",
  packet_integrity: "A review packet failed its integrity check.",
  gate_pairing: "Gate results do not pair with the current head.",
  conductor_output: "The Conductor's reply failed validation.",
  producer_output: "A planning reply failed validation.",
  storage_unavailable: "The API cannot reach its database right now.",
  [NETWORK_ERROR_CODE]: "Could not reach the API.",
  [BAD_RESPONSE_CODE]: "The API sent a response the console could not read.",
  [HTTP_ERROR_CODE]: "The request failed.",
};

export const FALLBACK_ERROR_MESSAGE = "Something went wrong.";

export function messageForCode(code: string): string {
  return ERROR_MESSAGES[code] ?? FALLBACK_ERROR_MESSAGE;
}

/** A 422's field problems, as given: `loc` joined with dots, then `msg`. */
export function describeFields(fields: readonly ValidationErrorField[]): string[] {
  return fields.map((field) => `${field.loc.join(".")}: ${field.msg}`);
}

/** One message plus any 422 field lines, for any thrown value. */
export function describeError(err: unknown): { message: string; details: string[] } {
  if (err instanceof ApiError) {
    return { message: messageForCode(err.code), details: describeFields(err.fields ?? []) };
  }
  return { message: FALLBACK_ERROR_MESSAGE, details: [] };
}

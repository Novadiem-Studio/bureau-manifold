import { tokenStore } from "../auth/token";
import type { ValidationErrorField } from "./types";

export type HttpMethod = "GET" | "POST" | "DELETE";

// Codes for failures that carry no API error code of their own.
export const NETWORK_ERROR_CODE = "network_error";
export const BAD_RESPONSE_CODE = "bad_response";
export const HTTP_ERROR_CODE = "http_error";

export class ApiError extends Error {
  readonly status: number;
  readonly code: string;
  readonly fields?: ValidationErrorField[];

  // `cause` keeps the original error of a network or body-read failure for debugging.
  constructor(
    status: number,
    code: string,
    fields?: ValidationErrorField[],
    options?: { cause?: unknown },
  ) {
    super(`API ${status}: ${code}`, options);
    this.name = "ApiError";
    this.status = status;
    this.code = code;
    this.fields = fields;
  }
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function isValidationField(value: unknown): value is ValidationErrorField {
  return (
    isRecord(value) &&
    Array.isArray(value.loc) &&
    value.loc.every((part) => typeof part === "string" || typeof part === "number") &&
    typeof value.msg === "string"
  );
}

// Bureau errors are `{error}` (422 adds `fields`). FastAPI's own 404/405 send `{detail}`, and a
// dead dev rewrite sends non-JSON; both fall back to a generic code.
function toApiError(status: number, body: unknown): ApiError {
  if (isRecord(body) && typeof body.error === "string") {
    const fields = Array.isArray(body.fields) ? body.fields.filter(isValidationField) : undefined;
    return new ApiError(status, body.error, fields);
  }
  return new ApiError(status, HTTP_ERROR_CODE);
}

function isAbort(err: unknown): boolean {
  return err instanceof DOMException && err.name === "AbortError";
}

type ReadResult = { ok: true; value: unknown } | { ok: false; code: string; cause?: unknown };

// A body that fails mid-read is a network failure; one that is not JSON is a bad response.
// Cancellation still rejects with the AbortError itself.
async function readJson(response: Response): Promise<ReadResult> {
  let text: string;
  try {
    text = await response.text();
  } catch (err: unknown) {
    if (isAbort(err)) {
      throw err;
    }
    return { ok: false, code: NETWORK_ERROR_CODE, cause: err };
  }
  if (text === "") {
    return { ok: true, value: null };
  }
  try {
    return { ok: true, value: JSON.parse(text) as unknown };
  } catch {
    return { ok: false, code: BAD_RESPONSE_CODE };
  }
}

/**
 * The one place the console talks HTTP. Relative `/v1/` paths only; the bearer is attached only
 * when the token store holds one. A 401 clears the token it was sent with (which opens the token
 * dialog) and rejects. No automatic retry.
 */
export async function apiFetch<T>(
  method: HttpMethod,
  path: string,
  body?: unknown,
  signal?: AbortSignal,
): Promise<T> {
  if (!path.startsWith("/v1/")) {
    throw new Error("apiFetch accepts relative /v1/ paths only");
  }
  const headers: Record<string, string> = { Accept: "application/json" };
  const token = tokenStore.get();
  if (token !== null) {
    headers.Authorization = `Bearer ${token}`;
  }
  const init: RequestInit = { method, headers, cache: "no-store", signal };
  if (body !== undefined) {
    headers["Content-Type"] = "application/json";
    init.body = JSON.stringify(body);
  }

  let response: Response;
  try {
    response = await fetch(path, init);
  } catch (err: unknown) {
    if (isAbort(err)) {
      throw err;
    }
    throw new ApiError(0, NETWORK_ERROR_CODE, undefined, { cause: err });
  }

  // Clear before reading the body, so a failed or aborted read cannot skip the invalidation.
  // Compare-and-clear: a stale in-flight 401 must not wipe a token saved since it was sent.
  // With no token both sides are null, so the first 401 in open mode still notifies.
  if (response.status === 401 && tokenStore.get() === token) {
    tokenStore.clear();
  }
  const parsed = await readJson(response);
  if (!response.ok) {
    throw toApiError(response.status, parsed.ok ? parsed.value : null);
  }
  if (!parsed.ok) {
    throw new ApiError(response.status, parsed.code, undefined, { cause: parsed.cause });
  }
  // Cast: the API is first-party and `T` mirrors its serializer (see types.ts); no runtime schema.
  return parsed.value as T;
}

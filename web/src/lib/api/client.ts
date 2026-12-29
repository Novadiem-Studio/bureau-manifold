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

  constructor(status: number, code: string, fields?: ValidationErrorField[]) {
    super(`API ${status}: ${code}`);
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

async function readJson(response: Response): Promise<{ ok: true; value: unknown } | { ok: false }> {
  const text = await response.text();
  if (text === "") {
    return { ok: true, value: null };
  }
  try {
    return { ok: true, value: JSON.parse(text) as unknown };
  } catch {
    return { ok: false };
  }
}

/**
 * The one place the console talks HTTP. Relative `/v1/` paths only; the bearer is attached only
 * when the token store holds one. A 401 clears the token (which opens the token dialog) and
 * rejects. No automatic retry.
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
    if (err instanceof DOMException && err.name === "AbortError") {
      throw err;
    }
    throw new ApiError(0, NETWORK_ERROR_CODE);
  }

  const parsed = await readJson(response);
  if (response.status === 401) {
    tokenStore.clear();
    throw toApiError(401, parsed.ok ? parsed.value : null);
  }
  if (!response.ok) {
    throw toApiError(response.status, parsed.ok ? parsed.value : null);
  }
  if (!parsed.ok) {
    throw new ApiError(response.status, BAD_RESPONSE_CODE);
  }
  // Cast: the API is first-party and `T` mirrors its serializer (see types.ts); no runtime schema.
  return parsed.value as T;
}

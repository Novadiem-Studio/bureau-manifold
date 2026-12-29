import { cleanup } from "@testing-library/react";
import { afterEach, vi } from "vitest";
import { assertNoUnmatchedRequests } from "./fakeApi";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  // A /v1/ request with no fake route fails the test here, not as a quiet network_error.
  assertNoUnmatchedRequests();
});

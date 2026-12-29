import { ApiError } from "../../lib/api/client";

/** The API refused a probe fetch route because it runs in open mode (403 probes_disabled). */
export function isProbesDisabled(err: unknown): boolean {
  return err instanceof ApiError && err.status === 403 && err.code === "probes_disabled";
}

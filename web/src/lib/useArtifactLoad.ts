import { useEffect } from "react";
import { ApiError } from "./api/client";
import { tokenStore } from "./auth/token";
import { WORKSPACE_POLL_MS } from "./config";
import { usePoll } from "./usePoll";

// Answers the API would repeat on a retry: the load stops and waits for the operator's Retry.
const REFUSED_STATUSES: ReadonlySet<number> = new Set([400, 403, 404, 409, 422]);

type Settled<T> = { ok: true; value: T } | { ok: false; error: ApiError };

async function settle<T>(load: Promise<T>): Promise<Settled<T>> {
  try {
    return { ok: true, value: await load };
  } catch (err: unknown) {
    if (err instanceof ApiError && (err.status === 401 || REFUSED_STATUSES.has(err.status))) {
      return { ok: false, error: err };
    }
    throw err;
  }
}

const once = () => true;

export interface ArtifactLoadState<T> {
  value: T | null;
  // A refusal (4xx) or the last transient failure (5xx, network); null once loaded.
  error: unknown;
  // A reload (after `refresh`) failed transiently while the earlier value is still shown. It
  // keeps retrying on usePoll's backoff; the next success clears this.
  reloadError: unknown;
  // The load got a 401. It waits, sending nothing, and reloads once a token is saved.
  waitingForToken: boolean;
  // Load again now (the Retry button).
  refresh: () => void;
}

/**
 * A one-shot load of one artifact read (a diff or one version's content). It stops after the
 * first answer: a value, a refusal the API would repeat, or a 401. Only 5xx and network failures
 * retry on usePoll's backoff. A 401 is never retried on a timer, so the token is cleared once; a
 * saved token reloads it. Remount (a new React key) to load a different target.
 */
export function useArtifactLoad<T>(
  load: (signal: AbortSignal) => Promise<T>,
): ArtifactLoadState<T> {
  const { data, error, refresh } = usePoll((signal) => settle(load(signal)), {
    intervalMs: WORKSPACE_POLL_MS,
    stopWhen: once,
  });
  const waitingForToken = data !== null && !data.ok && data.error.status === 401;

  useEffect(() => {
    if (!waitingForToken) {
      return;
    }
    // usePoll ignores tokens once halted, so this hook does the reload itself.
    return tokenStore.subscribe((token) => {
      if (token !== null) {
        refresh();
      }
    });
  }, [waitingForToken, refresh]);

  if (data !== null && data.ok) {
    return { value: data.value, error: null, reloadError: error, waitingForToken: false, refresh };
  }
  if (data !== null && !waitingForToken) {
    return { value: null, error: data.error, reloadError: null, waitingForToken: false, refresh };
  }
  return {
    value: null,
    error: waitingForToken ? null : error,
    reloadError: null,
    waitingForToken,
    refresh,
  };
}

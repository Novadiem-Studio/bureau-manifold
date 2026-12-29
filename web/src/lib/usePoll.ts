import { useCallback, useEffect, useRef, useState } from "react";
import { tokenStore } from "./auth/token";

export const POLL_MAX_BACKOFF_MS = 60000;

export interface PollOptions<T> {
  intervalMs: number;
  // Defaults to true. While false nothing loads and no timer runs.
  enabled?: boolean;
  // Checked after each successful load; true stops the poll until `refresh` is called.
  stopWhen?: (data: T) => boolean;
  // Measured from the poll's start (or the last `refresh`); past it no new load starts and
  // `expired` turns true.
  deadlineMs?: number;
}

export interface PollState<T> {
  // The last successful result; kept through later errors.
  data: T | null;
  // The last load's failure, cleared by the next success. The poll's own aborts never land here.
  error: unknown;
  // A load is in flight.
  loading: boolean;
  expired: boolean;
  // Load now, superseding any in-flight load. Also restarts a stopped or expired poll.
  refresh: () => void;
}

/** The delay before the next load after `failures` consecutive errors (0 = healthy). */
export function pollDelay(intervalMs: number, failures: number): number {
  if (failures === 0) {
    return intervalMs;
  }
  return Math.min(intervalMs * 2 ** failures, Math.max(intervalMs, POLL_MAX_BACKOFF_MS));
}

/**
 * Polls `load` every `intervalMs`. Aborts on unmount and when a newer load supersedes the
 * current one; skips loads while the tab is hidden and loads at once when it shows again;
 * doubles the delay on each consecutive error up to 60 s. When a bearer is saved (a token
 * set, never a clear), an active poll loads at once with its backoff reset.
 *
 * `load` and `stopWhen` may be inline functions: the latest ones are used without restarting.
 */
export function usePoll<T>(
  load: (signal: AbortSignal) => Promise<T>,
  opts: PollOptions<T>,
): PollState<T> {
  const { intervalMs, enabled = true, stopWhen, deadlineMs } = opts;
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [loading, setLoading] = useState(false);
  const [expired, setExpired] = useState(false);

  const loadRef = useRef(load);
  const stopWhenRef = useRef(stopWhen);
  const refreshRef = useRef<() => void>(() => undefined);

  useEffect(() => {
    loadRef.current = load;
    stopWhenRef.current = stopWhen;
  });

  useEffect(() => {
    if (!enabled) {
      return;
    }
    let disposed = false;
    let controller: AbortController | null = null;
    let timer: ReturnType<typeof setTimeout> | null = null;
    let failures = 0;
    let startedAt = Date.now();
    let halted = false; // stopped by stopWhen or the deadline
    let skippedWhileHidden = false;

    const clearTimer = () => {
      if (timer !== null) {
        clearTimeout(timer);
        timer = null;
      }
    };

    const schedule = () => {
      clearTimer();
      timer = setTimeout(run, pollDelay(intervalMs, failures));
    };

    function run() {
      clearTimer();
      if (disposed || halted) {
        return;
      }
      if (deadlineMs !== undefined && Date.now() - startedAt >= deadlineMs) {
        halted = true;
        controller?.abort();
        setExpired(true);
        setLoading(false);
        return;
      }
      if (document.hidden) {
        skippedWhileHidden = true;
        return;
      }
      controller?.abort();
      const current = new AbortController();
      controller = current;
      // A restart (enabled toggled, interval or deadline changed) starts a fresh, unexpired poll.
      setExpired(false);
      setLoading(true);
      loadRef.current(current.signal).then(
        (result) => {
          if (current.signal.aborted || disposed) {
            return;
          }
          failures = 0;
          setData(result);
          setError(null);
          setLoading(false);
          if (stopWhenRef.current?.(result) === true) {
            halted = true;
            return;
          }
          schedule();
        },
        (err: unknown) => {
          // Only this poll's own abort (superseded or unmounted) is silent; any other
          // AbortError is a failure like the rest, so the poll keeps going.
          if (current.signal.aborted || disposed) {
            return;
          }
          failures += 1;
          setError(err);
          setLoading(false);
          schedule();
        },
      );
    }

    const onVisibility = () => {
      if (!document.hidden && skippedWhileHidden) {
        skippedWhileHidden = false;
        run();
      }
    };

    const unsubscribe = tokenStore.subscribe((token) => {
      // A clear comes from a 401 and must not trigger a load; only a saved bearer does.
      if (token === null || halted) {
        return;
      }
      failures = 0;
      run();
    });

    refreshRef.current = () => {
      halted = false;
      failures = 0;
      startedAt = Date.now();
      run();
    };

    document.addEventListener("visibilitychange", onVisibility);
    run();

    return () => {
      disposed = true;
      clearTimer();
      controller?.abort();
      unsubscribe();
      document.removeEventListener("visibilitychange", onVisibility);
      refreshRef.current = () => undefined;
      // So a restart begins idle and unexpired, even if the tab is hidden and run() loads nothing.
      setExpired(false);
      setLoading(false);
    };
  }, [enabled, intervalMs, deadlineMs]);

  const refresh = useCallback(() => refreshRef.current(), []);

  return { data, error, loading: enabled && loading, expired, refresh };
}

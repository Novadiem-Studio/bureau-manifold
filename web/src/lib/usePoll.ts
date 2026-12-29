import { useCallback, useEffect, useRef, useState } from "react";
import { tokenStore } from "./auth/token";

export const POLL_MAX_BACKOFF_MS = 60000;

export interface PollOptions<T> {
  intervalMs: number;
  // Defaults to true. While false nothing loads and no timer runs.
  enabled?: boolean;
  // Checked after each successful load; true stops the poll until `refresh` is called.
  stopWhen?: (data: T) => boolean;
  // Measured from the poll's start (or the last `refresh`). At the deadline a timer aborts any
  // load in flight, stops the poll and turns `expired` true.
  deadlineMs?: number;
  // What the poll is about (a run slug, say). A change aborts the in-flight load, clears `data`
  // and `error`, and starts a fresh poll.
  resetKey?: string | number | null;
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
 * With `deadlineMs`, a timer fires at the deadline itself (not at the next due load): it aborts
 * a load in flight, stops polling and sets `expired`. `refresh` restarts the clock.
 *
 * `load` and `stopWhen` may be inline functions: the latest ones are used without restarting.
 * Changing `resetKey` is how a consumer switches target: the in-flight load is aborted, `data`
 * and `error` go back to null and the poll starts over. Changing `enabled`, `intervalMs` or
 * `deadlineMs` restarts the poll but keeps `data`.
 */
export function usePoll<T>(
  load: (signal: AbortSignal) => Promise<T>,
  opts: PollOptions<T>,
): PollState<T> {
  const { intervalMs, enabled = true, stopWhen, deadlineMs, resetKey = null } = opts;
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [loading, setLoading] = useState(false);
  const [expired, setExpired] = useState(false);
  const [seenResetKey, setSeenResetKey] = useState(resetKey);

  // A new target drops the old one's result during render, so it is never shown for the new one.
  if (seenResetKey !== resetKey) {
    setSeenResetKey(resetKey);
    setData(null);
    setError(null);
  }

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
    let deadlineTimer: ReturnType<typeof setTimeout> | null = null;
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

    const clearDeadline = () => {
      if (deadlineTimer !== null) {
        clearTimeout(deadlineTimer);
        deadlineTimer = null;
      }
    };

    const armDeadline = () => {
      clearDeadline();
      if (deadlineMs === undefined) {
        return;
      }
      deadlineTimer = setTimeout(() => {
        deadlineTimer = null;
        // A poll stopWhen already finished is done, not expired.
        if (halted) {
          return;
        }
        halted = true;
        clearTimer();
        controller?.abort();
        setExpired(true);
        setLoading(false);
      }, Math.max(0, startedAt + deadlineMs - Date.now()));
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
      if (document.hidden) {
        skippedWhileHidden = true;
        return;
      }
      controller?.abort();
      const current = new AbortController();
      controller = current;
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
            clearDeadline();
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
      setExpired(false);
      armDeadline();
      run();
    };

    document.addEventListener("visibilitychange", onVisibility);
    armDeadline();
    run();

    return () => {
      disposed = true;
      clearTimer();
      clearDeadline();
      controller?.abort();
      unsubscribe();
      document.removeEventListener("visibilitychange", onVisibility);
      refreshRef.current = () => undefined;
      // So a restart begins idle and unexpired, even if the tab is hidden and run() loads nothing.
      setExpired(false);
      setLoading(false);
    };
  }, [enabled, intervalMs, deadlineMs, resetKey]);

  const refresh = useCallback(() => refreshRef.current(), []);

  return { data, error, loading: enabled && loading, expired, refresh };
}

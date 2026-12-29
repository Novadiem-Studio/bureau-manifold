"use client";

import { useCallback, useEffect, useState } from "react";
import { listProjects } from "./api/endpoints";
import type { Project } from "./api/types";
import { tokenStore } from "./auth/token";
import { describeError } from "./errors";

export type ProjectsState =
  | { status: "loading" }
  | { status: "error"; message: string }
  | { status: "ready"; projects: Project[] };

/**
 * The project list for a form's menu: one listProjects per load, and only while `enabled`. A
 * failed load (a 401 most often) loads again once a bearer is saved, or on `retry()`.
 */
export function useProjects(enabled = true): { state: ProjectsState; retry: () => void } {
  const [state, setState] = useState<ProjectsState>({ status: "loading" });

  const needsLoad = enabled && state.status === "loading";
  useEffect(() => {
    if (!needsLoad) {
      return;
    }
    const controller = new AbortController();
    listProjects(controller.signal).then(
      (body) => setState({ status: "ready", projects: body.projects }),
      (err: unknown) => {
        if (!controller.signal.aborted) {
          setState({ status: "error", message: describeError(err).message });
        }
      },
    );
    return () => controller.abort();
  }, [needsLoad]);

  useEffect(
    () =>
      tokenStore.subscribe((token) => {
        if (token !== null) {
          setState((prev) => (prev.status === "error" ? { status: "loading" } : prev));
        }
      }),
    [],
  );

  const retry = useCallback(() => setState({ status: "loading" }), []);
  return { state, retry };
}

"use client";

import { useEffect, useId, useState, type FormEvent } from "react";
import { createRun, listProjects } from "../../lib/api/endpoints";
import type { Project, RunCreateBody, WorkflowId } from "../../lib/api/types";
import { tokenStore } from "../../lib/auth/token";
import { describeError } from "../../lib/errors";
import { Skeleton } from "../ui/Skeleton";

// A Record so that a WorkflowId added to types.ts fails typecheck here until it is listed.
// Insertion order is the menu order. The interview drawer shares this menu.
const WORKFLOWS: Record<WorkflowId, true> = {
  "build-review-cold": true,
  feature: true,
  "execute-plan": true,
  "bureau-lite": true,
  "bug-fix": true,
  "code-review": true,
};
export const WORKFLOW_IDS = Object.keys(WORKFLOWS) as WorkflowId[];
export const DEFAULT_WORKFLOW: WorkflowId = "build-review-cold";

type ProjectsState =
  | { status: "loading" }
  | { status: "error"; message: string }
  | { status: "ready"; projects: Project[] };

type SubmitState =
  | { status: "idle" }
  | { status: "sending" }
  | { status: "queued"; slug: string }
  | { status: "error"; message: string; details: string[] };

const inputClass = "rounded-md border border-line bg-panel-raised px-3 py-2 text-sm text-ink";

/** The "New Build" form: the direct path. It creates a run and never starts an interview. */
export function DispatchForm() {
  const [projectsState, setProjectsState] = useState<ProjectsState>({ status: "loading" });
  const [projectSlug, setProjectSlug] = useState("");
  const [slug, setSlug] = useState("");
  const [title, setTitle] = useState("");
  const [workflow, setWorkflow] = useState<WorkflowId>(DEFAULT_WORKFLOW);
  const [brief, setBrief] = useState("");
  const [submit, setSubmit] = useState<SubmitState>({ status: "idle" });
  const ids = {
    heading: useId(),
    project: useId(),
    slug: useId(),
    title: useId(),
    workflow: useId(),
    brief: useId(),
  };

  // One listProjects per load; a failed load (a 401 most often) loads again once a bearer is saved.
  const needsLoad = projectsState.status === "loading";
  useEffect(() => {
    if (!needsLoad) {
      return;
    }
    const controller = new AbortController();
    listProjects(controller.signal).then(
      (body) => setProjectsState({ status: "ready", projects: body.projects }),
      (err: unknown) => {
        if (!controller.signal.aborted) {
          setProjectsState({ status: "error", message: describeError(err).message });
        }
      },
    );
    return () => controller.abort();
  }, [needsLoad]);

  useEffect(
    () =>
      tokenStore.subscribe((token) => {
        if (token !== null) {
          setProjectsState((prev) => (prev.status === "error" ? { status: "loading" } : prev));
        }
      }),
    [],
  );

  if (projectsState.status === "loading") {
    return <Skeleton label="Loading projects" lines={3} />;
  }
  if (projectsState.status === "error") {
    return (
      <div className="flex flex-col items-start gap-2">
        <p role="alert" className="text-danger">
          Could not load projects. {projectsState.message}
        </p>
        <button
          type="button"
          onClick={() => setProjectsState({ status: "loading" })}
          className="rounded-md border border-line px-3 py-1 text-sm text-ink"
        >
          Retry
        </button>
      </div>
    );
  }
  const { projects } = projectsState;
  if (projects.length === 0) {
    return (
      <p className="text-ink-muted">
        No projects are registered yet. Register one through the API or MCP, then reload.
      </p>
    );
  }

  // The chosen project, or the first one until the operator picks.
  const selectedProject = projectSlug || (projects[0]?.slug ?? "");
  const sending = submit.status === "sending";

  const onSubmit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const body: RunCreateBody = {
      slug: slug.trim(),
      project_slug: selectedProject,
      title: title.trim(),
      workflow,
    };
    if (brief.trim() !== "") {
      body.initial_prompt = brief;
    }
    setSubmit({ status: "sending" });
    createRun(body).then(
      (reply) => setSubmit({ status: "queued", slug: reply.run.slug }),
      (err: unknown) => setSubmit({ status: "error", ...describeError(err) }),
    );
  };

  return (
    <form onSubmit={onSubmit} aria-labelledby={ids.heading} className="flex flex-col gap-3">
      <h3 id={ids.heading} className="text-sm font-semibold text-ink">
        New Build
      </h3>
      <div className="grid gap-3 md:grid-cols-2">
        <div className="flex flex-col gap-1">
          <label htmlFor={ids.project}>Project</label>
          <select
            id={ids.project}
            value={selectedProject}
            onChange={(event) => setProjectSlug(event.target.value)}
            className={inputClass}
          >
            {projects.map((project) => (
              <option key={project.slug} value={project.slug}>
                {project.slug}
              </option>
            ))}
          </select>
        </div>
        <div className="flex flex-col gap-1">
          <label htmlFor={ids.workflow}>Workflow</label>
          <select
            id={ids.workflow}
            value={workflow}
            onChange={(event) => setWorkflow(event.target.value as WorkflowId)}
            className={inputClass}
          >
            {WORKFLOW_IDS.map((id) => (
              <option key={id} value={id}>
                {id}
              </option>
            ))}
          </select>
        </div>
        <div className="flex flex-col gap-1">
          <label htmlFor={ids.slug}>Slug</label>
          <input
            id={ids.slug}
            required
            autoComplete="off"
            spellCheck={false}
            value={slug}
            onChange={(event) => setSlug(event.target.value)}
            className={`${inputClass} font-mono`}
          />
        </div>
        <div className="flex flex-col gap-1">
          <label htmlFor={ids.title}>Title</label>
          <input
            id={ids.title}
            required
            value={title}
            onChange={(event) => setTitle(event.target.value)}
            className={inputClass}
          />
        </div>
      </div>
      <div className="flex flex-col gap-1">
        <label htmlFor={ids.brief}>Brief (optional)</label>
        <textarea
          id={ids.brief}
          rows={3}
          value={brief}
          onChange={(event) => setBrief(event.target.value)}
          className={inputClass}
        />
      </div>
      <div className="flex items-center gap-3">
        <button
          type="submit"
          disabled={sending}
          aria-busy={sending}
          className="rounded-md bg-accent px-3 py-2 text-sm font-medium text-canvas disabled:opacity-50"
        >
          {sending ? "Queueing..." : "Queue build"}
        </button>
        {submit.status === "queued" && (
          <p role="status" className="text-ok">
            Build queued: <span className="font-mono">{submit.slug}</span>
          </p>
        )}
      </div>
      {submit.status === "error" && (
        <div role="alert" className="text-danger">
          <p>{submit.message}</p>
          {submit.details.length > 0 && (
            <ul className="list-disc pl-5">
              {submit.details.map((line) => (
                <li key={line}>{line}</li>
              ))}
            </ul>
          )}
        </div>
      )}
    </form>
  );
}

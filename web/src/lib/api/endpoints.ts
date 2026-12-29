// Typed /v1 endpoints. Each returns the response body exactly as the API sends it, envelope
// included (`{runs}`, `{run}`, `{checkpoint, applied}` ...); routes that answer unwrapped (run
// detail, interviews, telemetry, routing, diff) return the bare object.
import { apiFetch } from "./client";
import type {
  Artifact,
  ArtifactDiff,
  ArtifactKind,
  Checkpoint,
  Command,
  InterviewAnswerBody,
  InterviewFinish,
  InterviewStart,
  InterviewStartBody,
  InterviewState,
  Probe,
  ProbeUpsertBody,
  Project,
  Run,
  RunCreateBody,
  RunDetail,
  RoutingPolicy,
  RunStatus,
  Telemetry,
} from "./types";

const seg = (value: string) => encodeURIComponent(value);

export function getTelemetry(signal?: AbortSignal): Promise<Telemetry> {
  return apiFetch<Telemetry>("GET", "/v1/ops/telemetry", undefined, signal);
}

export function listProjects(signal?: AbortSignal): Promise<{ projects: Project[] }> {
  return apiFetch("GET", "/v1/projects", undefined, signal);
}

export function listRuns(
  query: { status: RunStatus; limit: number },
  signal?: AbortSignal,
): Promise<{ runs: Run[] }> {
  const qs = `status=${seg(query.status)}&limit=${query.limit}`;
  return apiFetch("GET", `/v1/runs?${qs}`, undefined, signal);
}

export function createRun(body: RunCreateBody, signal?: AbortSignal): Promise<{ run: Run }> {
  return apiFetch("POST", "/v1/runs", body, signal);
}

export function getRun(slug: string, signal?: AbortSignal): Promise<RunDetail> {
  return apiFetch("GET", `/v1/runs/${seg(slug)}`, undefined, signal);
}

export function sendRunMessage(
  slug: string,
  message: string,
  signal?: AbortSignal,
): Promise<{ command: Command }> {
  return apiFetch("POST", `/v1/runs/${seg(slug)}/messages`, { message }, signal);
}

export function listCheckpoints(
  slug: string,
  signal?: AbortSignal,
): Promise<{ checkpoints: Checkpoint[] }> {
  return apiFetch("GET", `/v1/runs/${seg(slug)}/checkpoints`, undefined, signal);
}

export function decideCheckpoint(
  id: number,
  decision: string,
  signal?: AbortSignal,
): Promise<{ checkpoint: Checkpoint; applied: boolean }> {
  return apiFetch("POST", `/v1/checkpoints/${id}/decide`, { decision }, signal);
}

export function startInterview(
  body: InterviewStartBody,
  signal?: AbortSignal,
): Promise<InterviewStart> {
  return apiFetch("POST", "/v1/interviews", body, signal);
}

export function answerInterview(
  slug: string,
  body: InterviewAnswerBody,
  signal?: AbortSignal,
): Promise<InterviewState> {
  return apiFetch("POST", `/v1/interviews/${seg(slug)}/answers`, body, signal);
}

export function finishInterview(slug: string, signal?: AbortSignal): Promise<InterviewFinish> {
  return apiFetch("POST", `/v1/interviews/${seg(slug)}/finish`, undefined, signal);
}

function artifactPath(slug: string, kind: ArtifactKind, name: string): string {
  return `/v1/runs/${seg(slug)}/artifacts/${seg(kind)}/${seg(name)}`;
}

export function getArtifact(
  slug: string,
  kind: ArtifactKind,
  name: string,
  versionNo: number,
  signal?: AbortSignal,
): Promise<{ artifact: Artifact }> {
  return apiFetch(
    "GET",
    `${artifactPath(slug, kind, name)}?version_no=${versionNo}`,
    undefined,
    signal,
  );
}

export function getArtifactDiff(
  slug: string,
  kind: ArtifactKind,
  name: string,
  from: number,
  to: number,
  signal?: AbortSignal,
): Promise<ArtifactDiff> {
  return apiFetch(
    "GET",
    `${artifactPath(slug, kind, name)}/diff?from_version=${from}&to_version=${to}`,
    undefined,
    signal,
  );
}

export function listProbes(signal?: AbortSignal): Promise<{ probes: Probe[] }> {
  return apiFetch("GET", "/v1/ops/probes", undefined, signal);
}

export function upsertProbe(body: ProbeUpsertBody, signal?: AbortSignal): Promise<{ probe: Probe }> {
  return apiFetch("POST", "/v1/ops/probes", body, signal);
}

export function runProbes(signal?: AbortSignal): Promise<{ probes: Probe[] }> {
  return apiFetch("POST", "/v1/ops/probes/run", undefined, signal);
}

export function deleteProbe(slug: string, signal?: AbortSignal): Promise<{ deleted: boolean }> {
  return apiFetch("DELETE", `/v1/ops/probes/${seg(slug)}`, undefined, signal);
}

export function getRoutingPolicy(signal?: AbortSignal): Promise<RoutingPolicy> {
  return apiFetch<RoutingPolicy>("GET", "/v1/ops/routing", undefined, signal);
}

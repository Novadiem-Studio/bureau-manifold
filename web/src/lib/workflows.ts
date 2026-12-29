import type { WorkflowId } from "./api/types";

// A Record so that a WorkflowId added to types.ts fails typecheck here until it is listed.
// Insertion order is the menu order, shared by the New Build form and the interview drawer.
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

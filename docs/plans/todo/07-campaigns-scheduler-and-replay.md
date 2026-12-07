# Plan 07 — Multi-Run Campaign Scheduler (`80%` Quota Pause) and Held-Out Evaluation Replay

- **Campaign Run:** `4a`
- **Milestone / Criteria:** Milestone 4 (`AC-12`, `AC-13`)
- **Depends on:** `3b`
- **Primary Owner Domain:** Backend (`The Systemsmith`)

## 1. Objective
Implement multi-run campaign orchestration (`campaign_create`, `campaign_get`, and `campaign_scheduler.py` respecting dependency DAGs and the `quota_pause_pct` 80% usage band, `AC-12`) plus the offline evaluation replay harness (`eval/replay.py`, `AC-13`) over external held-out defect packets, and wire closeout lesson promotion (`bureau.lessons` -> optional `ExternalContextBridge`).

## 2. Scope & Chunks
1. **C1 — Campaign Repository, MCP/REST Tools & `campaign_scheduler.py` (`Systemsmith`):**
   - Add repository methods for `bureau.campaigns`, `bureau.campaign_runs`, and `bureau.campaign_dependencies`.
   - Expose `campaign_create` and `campaign_get` on bare-root MCP and `/v1/campaigns/*`.
   - Implement `src/bureau/rules/campaigns.py` (topological dependency readiness + `quota_pause_pct` threshold evaluation) and `src/bureau/worker/campaign_scheduler.py` advancing unblocked `campaign_runs` and pausing the campaign cleanly with a checkpoint/webhook notification whenever session or weekly quota reaches `>= quota_pause_pct` (default `80%`).
2. **C2 — `eval/replay.py` Held-Out Packet Harness & Lesson Promotion (`Systemsmith`):**
   - Build `ops/replay.py` (`eval` CLI entrypoint) that loads external held-out diff/spec cases from a caller-supplied path outside the public repo, runs clean-room Cold Challenger staging + verdict parsing, scores blocker recall / false-positive rate + token cost, and writes a JSON/Markdown scorecard without committing private cases to the repo.
   - Wire `bureau.lessons` recording + optional `ExternalContextBridge.publish_promoted_lesson` on run completion.

## 3. Acceptance & Exit Criteria
- `AC-12`: Campaign DAG test proves dependent runs wait for upstream completion and that simulated `81%` quota usage pauses scheduling before launching the next run.
- `AC-13`: `ops/replay.py` executes end-to-end against synthetic invented test fixtures in CI and accepts external corpus directories via CLI flag.

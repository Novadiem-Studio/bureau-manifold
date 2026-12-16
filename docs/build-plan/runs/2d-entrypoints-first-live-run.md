# Run 2d — Minimal API and worker entrypoints, then one live `build-review-cold` job


Phase: Milestone 2 — Intake, External Bridge, Web Console & Ops
Status: done 2026-12-16 — PR #30 merged (`ae3be48`), Issue #29 closed
Size: S to M (2 chunks + 1 operator-gated live step). The real `GitWorktreeManager` and `GhCliDeliveryTransport` exist but have only been exercised through fakes and a local bare repo, so the live step may surface work.
Depends on: 2b ✓ (merged `3283459`, including prompts 06 and 07 in `src/bureau/api/`)
Workflow & Plan: `execute-plan` on `docs/plans/todo/09-entrypoints-and-first-live-run.md`

## Why this run exists
After runs `1`, `2a` and `2b`, Manifold has a migration command and nothing else that starts: no API server entrypoint, no worker command, and every end-to-end test drives a scripted provider. No real spawn has run. Two of the spec's three outcome measures (100% spawn accounting, parked runs cost zero processes and tokens) can only be shown by a real job, and the plan leaves the entrypoints to `4b`, the last run. This run pulls the smallest possible entrypoints forward and spends one small real job to prove the spine before five more runs are built on it.

There is a second reason. A main purpose of moving run state into Postgres is evaluation: review counts, timings and costs queryable in one place instead of mined from log files. That data only exists for jobs Manifold itself runs. Today every Manifold build run is still recorded by Bureau 1.x in flat files, so the database holds no real run to analyse. This run produces the first real rows and a first evaluation query over them, which also tells us early whether the schema records what the evaluations need.

It does not measure Conductor token share. `build-review-cold` makes no Conductor calls; that measure waits for `3a` and `3b`.

## Scope — chunks C1–C2 and gate G1
- **C1** `src/bureau/api/main.py`: a `uvicorn` entrypoint that reads `BUREAU_DATABASE_URL` and the auth config from the environment, binds loopback only, and refuses to start without an auth config. `AuthConfig` exists on the 2b branch (HS256 secret or JWKS URL) but has no environment loader yet; if 2b closes without one, this chunk adds it. Also `ops/dev_token.py`, which mints a short-lived HS256 bearer from the same secret so the operator can call `project_upsert` and `run_create` at G1. Open mode stays reachable from tests only, never from the entrypoint. No webhook secret, notifier or external-context bridge is wired here: they stay on their null defaults.
- **C2** `src/bureau/worker/main.py`: a drain command that calls `StepWorker.step_once()` until the queue is empty and then exits 0 (the burst-and-park contract in `FR-2`), built on the real `ClaudeCliProvider`. Tests use the scripted provider: empty queue exits 0, a queued job is processed once, `SIGTERM` mid-job leaves no `started` spawn.
- **G1 `[EXTERNAL-ACTION]`, operator go required** One live `build-review-cold` job against a throwaway private repository the operator names at the gate. The task is fixed and tiny (add one pure function and its test). The run parks at G1 with the exact commands and the cost note; nothing live happens without the operator's go in that session.

## Carried security items: what moves here and what stays in `4b`
The 2b run parked several items on plan 08 because that is where the entrypoint lived. Moving the entrypoint moves the trigger for some of them.

Moves into this run:
- Wire the auth config from the environment and bind loopback (2b carried item "no production entrypoint until plan 08", the auth and bind parts).
- The entrypoint never starts in open mode. That covers the DNS-rebinding concern without the Host allowlist only if every route, the bare-root MCP `POST /` included, rejects a request with no bearer. That middleware is 2b prompts 06 and 07 and is not built yet, so this run's cold review must confirm it against the merged code; if any route is open, the Host allowlist moves into this run.

Stays in `4b` (not reachable from this run's entrypoint, since those adapters stay null):
- Webhook secret and `HttpWebhookNotifier` env wiring, with the `httpx2` logger cap or redaction and the overall request timeout that go with it.
- External-context bridge env wiring and https-only bearer (issue 9).
- Host allowlist, signed timestamp window, MCP OAuth protected-resource metadata.
- Probe pool threads outliving the 30 s deadline.
- The long-running `SIGTERM` polling loop with a heartbeat file, containers, compose, backups.

## Acceptance criteria owned
None new. This run is the live proof of `AC-3`, `AC-4` and `FR-2`, which runs `1` and `2a` proved against scripted providers. Adding a new `AC` for "a real job has run" is the operator's call; the spec maps criteria 1:1 to milestones and this draft does not change it.

## Out of scope
Containers, compose, backups and cutover (`4b`). The web console (`2c`). Any workflow other than `build-review-cold` (`3a`, `3b`). Any change to the 2b auth, webhook or probe code beyond reading its config.

## Exit criteria
All are state checks, not printed output:
- `ruff`, `mypy --strict` and `pytest` pass on Postgres 17 CI, including the new entrypoint tests. The live job is not part of CI.
- The API entrypoint exits non-zero with a fixed message when no auth config is present, and when asked to bind a non-loopback address.
- After G1: the run row reached its terminal or parked state; every `spawns` row for the run is closed (zero rows in `started`) and carries real token counts from the CLI envelope, not zeros.
- After G1: the cold-review verdict's `git_head_sha` and diff hash match the pushed branch head.
- After G1: no `worker_jobs` row is leased, and no worker or `claude` process started by the run is alive.
- After G1: one read-only SQL report (`ops/run_report.sql`) returns, for the run, from the database alone: spawns by role with configured and actual model, attempt, rework flag, turns, the five token counts and wall time (`spawns`); verdicts by review mode with decision and finding counts by severity (`verdicts`, `findings`); gate runs with duration and outcome tag (`gate_runs`); time parked per checkpoint and who decided (`checkpoints`).
- The run log lists what the report cannot answer. Known before the run, from the columns in `0001_initial.sql`: no cost in dollars (tokens only, so a price table is needed); no usage-percentage readings; `spawns` links to a run but, as far as the columns read show, not to a phase, prompt or plan unit, so cost per prompt cannot be reported; worker active time between claim and park is not on a run-level row. Each gap is filed for `3a`, `3b` or `4a`.
- The run log below records the spawn count, tokens per spawn, wall time and the operator-observed quota change for the one job.

## Cost note for G1
Two short spawns (one coder, one cold reviewer) on a one-function task, each under the provider's subprocess timeout. The token cost is unmeasured today; recording it is half the purpose. The Delegate states the session and weekly usage readings before asking for the go, and the usual stop rule (80%) applies.

## Run log
- **Adopted** 2026-12-14 21:15 MST by the Envoy; Delegate spawned as a subagent. Branch `bureau/20261214-2d-entrypoints-first-live-run` from `41d8d16`, issue #29, PR #30.
- **Checkpoint 01 (design):** 01-1 PROCEED. The Host allowlist (#21) stays in `4b`: with the entrypoint, only `GET /v1/health` answers without a bearer.
- **Paused** 2026-12-14 22:07 MST at the checkpoint 02 boundary (5-hour usage 83%); resumed 2026-12-15 18:00 MST on the operator's word.
- **Checkpoint 02 (prompt folder):** Challenger r1 0 blockers, 11 warnings fixed; r2 1 blocker (G1 gate tag) and 12 warnings fixed; 02-1 PROCEED. 10 prompts, G1 as prompt 10.
- **Checkpoints 03 and 04 (phases 1 and 2):** CI-mode gate green on `843eb55` and `7770ca0` (812 passed, 1 live test deselected); 03-1 and 04-1 PROCEED.
- **Checkpoint 05 (G1):** parked for the operator. Go given 2026-12-15 21:12 MST ("go after the reset", new throwaway private repository); run 2026-12-16 09:04 MST, one drain, no retry.
- **G1 result:** `first_live_check` 7 of 7 PASS (run state, no started spawns, spawn tokens, verdict head, verdict diff, no leased job, no leftover process); `pytest -m live` passed; worker exit 0; run parked at `awaiting_merge_approval` with its external-action checkpoint open.
- **G1 spawns (3 against 2 expected, 6 ceiling):**

  | Spawn | Role | Configured / actual model | Attempt | Rework | Turns | Input | Cache create | Cache read | Output | Wall time |
  |---|---|---|---|---|---|---|---|---|---|---|
  | 1 | coder (`mage`) | sonnet / sonnet | 1 | no | 6 | 10 | 74,511 | 343,275 | 1,124 | 16.6 s |
  | 2 | coder (`mage`) | sonnet / opus (bounce escalation) | 2 | yes | 4 | 8 | 74,538 | 257,959 | 830 | 16.2 s |
  | 3 | cold reviewer | opus / opus | 1 | no | 5 | 4 | 5,356 | 4,004 | 604 | 6.6 s |

  Totals: 15 turns; 22 input, 154,405 cache-create, 605,238 cache-read, 2,558 output, 0 advisor tokens; 39.4 s spawn time, 1 min 15 s run elapsed. Attempt 1 ended with no commit and was bounced; the schema does not record why (#37). Cold review APPROVED with 0 findings; one `unittest` gate, exit 0, 165 ms.
- **Quota change:** 5-hour 3% to 27%, weekly 45% to 49% (09:03 to 09:19 MST). An upper bound: the window also covers the final gate, two cold reviews and issue filing.
- **Report gaps** (what `ops/run_report.sql` cannot answer from the database), each filed: dollar cost #31; usage readings #32; spawn to phase, prompt or plan unit #33; worker active time #34; actual model id #35; gate `outcome_tag` #36; bounce reason #37; time per phase #38; `elapsed` keeps counting after park #39. Tokens of timed-out or terminated spawns are lost (tracked with #40).
- **Checkpoint 06 (final):** 06-1 REVISE (plan move outside declared scope; scope widened, no new head); CI final gate green on `eab8dd4`; 06-2 PROCEED. Envoy second-pass cold Challenger (opus, fresh context) PROCEED, 0 blockers, route sweep confirmed; paired with the green final gate by `terminal-pairing.sh` (exit 0). Merged 2026-12-16 09:22 MST as `ae3be48` (merge commit).
- **Follow-ups filed:** #31 to #44 by the run; #45 (`--report` free text), #46 (leftover-process fingerprint tied to provider argv), #47 (worker temp-dir root) from the Envoy's second pass; a note on #20 about the bearer-exempt webhook route.
- **Not fixed:** stale wording in the done prompt folder (spec and prompt 10 say "eleven" gaps; prompts 01 and 08 show superseded defaults). The spec records the amendments.

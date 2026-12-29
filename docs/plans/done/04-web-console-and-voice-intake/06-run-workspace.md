# 06 — web: docked run workspace (chunk C3b)

Coder: The Mage (model tier strong, `opus`; agent type `bureau-web-specialist`; skills `novadiem-engineering` + `react-nextjs`)
Execution-profile: role-default
Plan: `../04-web-console-and-voice-intake.md` chunk C3 (Zone 3). Run plan Phase 3. Consumes `getRun`, `getArtifact`, `getArtifactDiff`, `sendRunMessage` (prompt 01), `usePoll` (prompt 02), `OptionButtons`, `RatificationView`, `SpecMarkdown` (prompt 03), and `Console`'s `selectedSlug` and `onGrillRevise` (prompt 05).
ACs proven: AC-13, AC-23, AC-25(iv), AC-26.
Reviewability: `web/src/lib/timeline.ts`, `web/src/components/workspace/`, `Console.tsx`, two test files; no new dependency. Stop before Zone 4 (prompt 08).

Read first: `00-index.md` in this folder, sections "Precedence" and "Non-negotiable gotchas". They apply to this prompt.

## Do

1. `web/src/lib/timeline.ts` (pure): merge `spawns[]` (`started_at`, `ended_at`, `role`), `checkpoints[]` (`raised_at`, `resolved_at`, `kind`), `gate_runs[]` (`created_at`, `gate_name`, `exit_code`) and `verdicts[]` (`created_at`, `decision`) into one event list ordered by each row's own timestamp, ties broken by kind then id. A null end time yields only the start event.
2. `web/src/components/workspace/RunWorkspace.tsx`: polls `getRun(slug)` every `WORKSPACE_POLL_MS` while a run is selected. Header from `run.*` with a current-phase badge showing `run.phase` verbatim. Loading skeletons, an empty state when nothing is selected, an error state with a retry control.
3. Checkpoints panel (in the workspace): all of `checkpoints[]`. Resolved ones show `decision_text` and `decided_source`. An open non-`grill` checkpoint renders `OptionButtons`. An open `grill` checkpoint shows only "Review spec", which renders `RatificationView` for the run; never an inline approve. "Request Edits" chosen there (`applied: true`) calls the same `onGrillRevise(slug)` that `Console` gives the inbox, reopening the drawer. A `revise` option on any other kind is decided inline and never opens it.
4. `EventTimeline.tsx`: renders the merged list. The API has no phase history; do not invent one.
5. `TokenLedger.tsx`: per spawn `role`, `configured_model`, `actual_model`, `override_reason`, `attempt_no`, `is_rework`, `status`, `turns`, `input_tokens`, `cache_create_tokens`, `cache_read_tokens`, `output_tokens`, `advisor_tokens` as returned. **No totals row and no sum anywhere.**
6. `GateResults.tsx`: `gate_name`, `mode`, `exit_code`, `duration_ms`, `head_sha`, `surfaces`. The API sends no log text; show no log area. `Findings.tsx`: each verdict's `review_mode`, `decision`, `created_at` and each finding's `severity`, `code`, `root_domain`, `anchor_path`, `anchor_quote`, `summary`, `status`, all plain text.
7. `ArtifactPanel.tsx`: group `artifacts[]` by `(kind, name)` and list their `version_no` values. With two or more, default from = second-highest, to = highest, and call `getArtifactDiff`; render `unified_diff` with added and removed lines styled by their line prefix (no diff library). With one version there is no diff. Content view via `getArtifact`: `SpecMarkdown` for `spec` and `plan`, preformatted text for other kinds.
8. `SteeringChat.tsx`: sends `sendRunMessage(slug, message)` (1 to 10000 characters) and appends the returned `command.body_text` to a list labelled "Sent this session". There is no history route. Keep the list per run slug in state that survives switching runs; no storage of any kind.
9. `web/src/components/Console.tsx`: dock the workspace in Zone 3, driven by `selectedSlug`.
10. Tests:
    - `web/src/lib/__tests__/timeline.test.ts` (AC-23(i)): interleaved timestamps, tie break, null end time.
    - `web/src/components/workspace/__tests__/workspace.test.tsx`: AC-13 (with versions 1 and 2 the panel requests `GET .../artifacts/spec/spec.md/diff?from_version=1&to_version=2` and renders added and removed lines; a sent message appends `command.body_text`); AC-23(ii)-(iv) (phase badge verbatim; ledger values as returned with no cell holding a sum of fixture values; gate rows; verdict and finding text); AC-25(iv) (error state with retry when `GET /v1/runs/{slug}` fails); AC-26 (open `grill`: "Review spec", no inline buttons; clicking it renders `RatificationView` with the text from `...spec.md?version_no=N`, N from the checkpoint's `artifact_version_id`, and its options; no decide until an option is clicked there. A non-grill open checkpoint renders inline buttons from its own options). Also: "Request Edits" in the workspace's `RatificationView` sends one `revise` decide and calls `onGrillRevise` with the run slug; an inline `revise` on a non-grill checkpoint does not call it.

## Checkpoint (green before 07 or 08; phase 3 integration gate)

Seams under test: `timeline` merge function, workspace rendered behavior and request log. Load `docs/conventions/tdd-seams.md` from the Bureau install and mutation-verify these before handoff (for example: add a totals row, swap the diff's from and to, render inline buttons for `grill`, drop the tie break).

1. GW:

```sh
export NEXT_TELEMETRY_DISABLED=1; cd web && pnpm install --frozen-lockfile && pnpm lint && pnpm typecheck && pnpm test && pnpm build
```

2. Stage named paths under `web/`, commit, then run the guards from the worktree root. All exit 0.

G1 `backend-frozen`:
```sh
git diff --quiet b1f7f6155b39afbd7e68d0f8e9bb0bc1ec104211 HEAD -- src migrations tests ops pyproject.toml uv.lock
```
G2 `web-pins-exact`:
```sh
node -e 'const p=JSON.parse(require("child_process").execFileSync("git",["show","HEAD:web/package.json"]));const w={dependencies:{next:"16.4.6",react:"19.3.0","react-dom":"19.3.0","markdown-it":"15.2.2"},devDependencies:{"eslint-config-next":"16.4.6",tailwindcss:"4.3.3","@tailwindcss/postcss":"4.3.3",typescript:"5.9.3",eslint:"9.39.5",vitest:"5.1.2",vite:"8.4.6","@vitejs/plugin-react":"6.4.0",jsdom:"31.3.0","@testing-library/react":"16.3.3","@testing-library/dom":"10.4.2","@types/react":"19.3.4","@types/react-dom":"19.3.0","@types/node":"24.19.5"}};const bad=[];for(const s of Object.keys(w)){const a=p[s]||{};for(const k of new Set([...Object.keys(a),...Object.keys(w[s])]))if(a[k]!==w[s][k])bad.push(s+" "+k+": "+a[k]+" (want "+w[s][k]+")")}for(const s of ["peerDependencies","optionalDependencies","bundleDependencies","bundledDependencies","overrides","resolutions"])if(p[s])bad.push("unexpected "+s);if(p.pnpm&&p.pnpm.overrides)bad.push("unexpected pnpm.overrides");if(p.packageManager!=="pnpm@9.15.9")bad.push("packageManager: "+p.packageManager);if(bad.length){console.error(bad.join("\n"));process.exit(1)}'
```
G3 `verify-job-unchanged`:
```sh
python3 -c 'import re,subprocess,sys;g=lambda r:subprocess.run(["git","show",r+":.github/workflows/ci.yml"],capture_output=True,check=True).stdout;b=g("b1f7f6155b39afbd7e68d0f8e9bb0bc1ec104211");n=g("HEAD");t=n[len(b):].decode();ok=n.startswith(b) and re.match(r"\n?  web:\n",t) is not None and re.findall(r"(?m)^ {0,2}\S",t)==["  w"] and re.search(r"(?m)^    runs-on: ubuntu-latest$",t) is not None and "self-hosted" not in t;sys.exit(0 if ok else 1)'
```
G4 `cleanroom`:
```sh
python3 -c 'import subprocess,sys;r=subprocess.run(["git","grep","-nIE","-e","claude[.]ai","-e","/U[s]ers/","-e","/home/[a-z]","-e","[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+([.][A-Za-z0-9-]+)*[.][A-Za-z]{2,}([^A-Za-z0-9-]|$)","-e","(^|[^0-9.])(10([.][0-9]{1,3}){3}|192[.]168([.][0-9]{1,3}){2}|172[.](1[6-9]|2[0-9]|3[01])([.][0-9]{1,3}){2})([^0-9]|$)","HEAD","--","web",".github/workflows/ci.yml","docs/build-plan/runs/2c-web-console-and-voice.md","docs/plans/todo/04-web-console-and-voice-intake.md","docs/plans/todo/04-web-console-and-voice-intake","tests/api/test_ops_routing.py","src/bureau/services/ops.py","src/bureau/api/serializers.py","src/bureau/api/app.py",":(exclude)web/pnpm-lock.yaml"],capture_output=True,text=True);r.returncode>1 and sys.exit(2);h=[l for l in r.stdout.splitlines() if "noreply@anthropic.com" not in l];print("\n".join(h));sys.exit(1 if h else 0)'
```
G5 `cleanroom-urls`:
```sh
python3 -c 'import re,subprocess,sys;r=subprocess.run(["git","grep","-ohIE","https?://[A-Za-z0-9.-]+","HEAD","--","web",".github/workflows/ci.yml","docs/build-plan/runs/2c-web-console-and-voice.md","docs/plans/todo/04-web-console-and-voice-intake.md","docs/plans/todo/04-web-console-and-voice-intake","tests/api/test_ops_routing.py","src/bureau/services/ops.py","src/bureau/api/serializers.py","src/bureau/api/app.py",":(exclude)web/pnpm-lock.yaml"],capture_output=True,text=True);r.returncode>1 and sys.exit(2);h=sorted({re.sub(r"^.*://","",l) for l in r.stdout.splitlines()});bad=[x for x in h if not re.fullmatch(r"127[.]0[.]0[.]1|localhost|unpkg[.]com|www[.]w3[.]org|([a-z0-9-]+[.])+invalid",x)];print("\n".join(bad));sys.exit(1 if bad else 0)'
```
G7 `allowed-paths`:
```sh
python3 -c 'import fnmatch,subprocess,sys;a=["web/*",".github/workflows/ci.yml","docs/build-plan/runs/2c-web-console-and-voice.md","docs/plans/todo/04-web-console-and-voice-intake.md","docs/plans/todo/04-web-console-and-voice-intake/*"];c=subprocess.run(["git","diff","--no-renames","--name-only","b1f7f6155b39afbd7e68d0f8e9bb0bc1ec104211","HEAD"],capture_output=True,text=True,check=True).stdout.split("\n");bad=[p for p in c if p and not any(fnmatch.fnmatchcase(p,g) for g in a)];print("\n".join(bad));sys.exit(1 if bad else 0)'
```
G6 `tree-clean` (run last):
```sh
test -z "$(git status --porcelain --untracked-files=all)"
```

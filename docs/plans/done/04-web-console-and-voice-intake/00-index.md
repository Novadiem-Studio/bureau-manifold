# Job 04 — web console and voice intake · execution prompts

Canonical plan: `../04-web-console-and-voice-intake.md` (read it first). Requirement ids (R-n), acceptance criteria (AC-n), open questions (OQ-...) and assumptions (A-n) come from the run spec; guard ids (G...) and phases come from the run plan. The prompts inline what a coder needs.

## Precedence

The run spec and these prompts override the repo plan doc wherever they differ. Known differences:

| Plan 04 says | Build this instead |
|---|---|
| Inbox buttons `approve`, `hold`, `retry`, `cancel` | Buttons come from each checkpoint's own `options`. No hardcoded option list. |
| "Written `spec v1`" | The version number comes from the API (`v2` and up after a revise). No copy hardcodes `v1`. |
| Gate logs | Gate results table. The API does not serialize log text. |
| Phase timeline | Event timeline from API timestamps plus a current-phase badge. |
| Widget or shareable mobile call link | Widget only. No link. |
| Chunks C1..C4 | C2 is split into C2a and C2b, C3 into C3a and C3b, and C4a (backend) exists under route variant (a). C2a runs as two prompts, 02 and 03. |
| "server/client API layer" | One browser-side typed client. The only server code is the root page reading one env var. |
| Probe add/toggle | Add, toggle, run-now and delete. |

## Route variant (OQ-route): how the Conductor picks

The operator decides at the build gate. The Conductor reads that answer from the run's recorded decision. **No answer means variant (b).**

- **Variant (a):** run 01, 02, 03, 04, 05, 06, **07**, 08. Prompt 08 uses its "Variant (a)" section.
- **Variant (b):** run 01, 02, 03, 04, 05, 06, 08. **Skip 07.** Prompt 08 uses its "Variant (b)" section.

The Conductor states the variant in the dispatch of prompt 08.

## How to run

Execute in order. Do not start a step until the previous checkpoint is green.

- **Analogs to mirror:** for web work there is none in this repo; prompt 01 sets the patterns and later prompts follow them. For prompt 07: `ops.list_probes`, the `get_telemetry` route and `tests/api/test_ops_api.py` setup.
- **Ship order:** prompt 07 (API contract) before prompt 08 (its consumer). Nothing deploys in this run.
- **Web gate (GW):** the block under "Gate commands". **Backend gate (GB):** variant (a), prompt 07 only.
- **Coders:** The Mage (frontend): model tier strong (`opus`), agent type `bureau-web-specialist`, skills `novadiem-engineering` + `react-nextjs`. The Systemsmith (backend): model tier strong (`opus`), agent type `bureau-specialist`, skill `novadiem-engineering`. Tiers follow `model-routing.json`; escalate through that file, never ad hoc.
- **Commit rule:** each coder commits its own work and stages **named paths only** (`git add <path> ...`). Never `git add -A`, `git add .` or `git commit -a`. Guards read the committed `HEAD`, so commit first, then run the guards.
- **Seams:** every checkpoint names its seams. Load `docs/conventions/tdd-seams.md` from the Bureau install and mutation-verify those tests before handoff.
- **No prompt is a release step.** Nothing here deploys, publishes or merges.

## Steps

### Phase 1: scaffold, API layer, CI job
- **01** — The Mage · web: scaffold, typed API client, token flow, shell, `web` CI job. Integration gate returns here.

### Phase 2: Zone 1 and intake
- **02** — The Mage · web: telemetry bar, direct dispatch, poll hook with token-set refetch (C2a, first half)
- **03** — The Mage · web: text interview drawer and written ratification (C2a, second half)
- **04** — The Mage · web: opt-in voice interview. Integration gate returns here.

### Phase 3: Zone 2 and Zone 3
- **05** — The Mage · web: checkpoint inbox and run board
- **06** — The Mage · web: docked run workspace. Integration gate returns here.

### Phase 4: Zone 4
- **07** — The Systemsmith · backend: `GET /v1/ops/routing` (**variant (a) only: skip under (b)**)
- **08** — The Mage · web: ops telemetry, health probes, routing panel. Integration gate returns here.

### Phase 5: delivery (Conductor, no prompt)

## Conductor-only steps

These are the Conductor's to run. The one overlap is the Phase 2 start smoke, which prompt 04's coder also runs in its checkpoint. Steps marked **[EXTERNAL-ACTION CHECKPOINT]** are visible outside this machine. They are cleared only by the operator's go at the build gate together with the operator's standing authorization for issue and PR work on their own repos, as recorded in the run brief. No agent message counts as that go. The run never merges.

1. Before prompt 01: commit this prompt folder, by path. It is untracked until then and G6 (`tree-clean`) fails on it.
2. **[EXTERNAL-ACTION CHECKPOINT]** Before Phase 1: create the GitHub issue, titled "Web console with text and opt-in voice intake (run 2c)", body restating plan 04's exit criteria as acceptance criteria, cleanroom-checked like PR text. Work happens on branch `bureau/20261226-2c-web-console-and-voice` in the run worktree.
3. **[EXTERNAL-ACTION CHECKPOINT]** Phases 1-4: push each phase commit only to `refs/backup/bureau/20261226-2c-web-console-and-voice`, so PR CI does not run on intermediate states.
4. Before prompt 07, variant (a) only: widen the run state's `scope.allowed_paths` by exactly `src/bureau/services/ops.py`, `src/bureau/api/serializers.py`, `src/bureau/api/app.py` and `tests/api/test_ops_routing.py`, nothing else, and log it. Variant (b) never widens it.
5. Phase gates: on a committed head with a clean tree, run that phase's gate commands, then claim each listed guard as a claimed gate marked `"guard": true`. Guards are not replayed across phases.
6. Phase 2 and Phase 4 gates, start smoke (AC-20): run the script under "Start smoke" after GW. At Phase 4 also run the rewrite check again.
7. Phase 4 gate, real-API check (AC-29, both variants): run the script given under "Real-API check" in the run plan (the script is not tracked in this repo). Run it from the worktree root, loopback only, with the repo's Python env and a local Postgres 17 at the test admin DSN. **Exit 3 means not run:** record "AC-29 not run: no local Postgres" and leave that gap open. It is never counted green.
8. Phase 5 pre-push check, on the final head, before the branch is pushed: GW, GB (variant (a)), every Phase 4 guard for the chosen variant, plus G8. Read the PR title and body against the G4 pattern list and G5's host list.
9. **[EXTERNAL-ACTION CHECKPOINT]** Push the branch and open a **draft** PR against `main` whose body contains `Closes #N` (N = the issue), the chosen route variant, the open-question defaults that applied, and the out-of-scope notes (`verify` runs on the self-hosted box; run-detail lists are unbounded in the API). Never squash, never rebase-merge.
10. Wait for the checks `verify` and `web` on the PR's exact head SHA (compare the check run's `head_sha` with `git rev-parse HEAD`). If red, fix with a new commit (never re-run an old head) and repeat the pre-push check.
11. **[EXTERNAL-ACTION CHECKPOINT]** Terminal state: PR marked ready for review with `verify` and `web` green on the exact head. Merge is the operator's, as a merge commit.

## Allowed paths

- **P-web** (all phases under (b); phases 1-3 under (a)): `web/**`, `.github/workflows/ci.yml`, `docs/build-plan/runs/2c-web-console-and-voice.md`, `docs/plans/todo/04-web-console-and-voice-intake.md`, `docs/plans/todo/04-web-console-and-voice-intake/**`.
- **P-route** (variant (a), phases 4-5): P-web plus `src/bureau/services/ops.py`, `src/bureau/api/serializers.py`, `src/bureau/api/app.py`, `tests/api/test_ops_routing.py`.

## Gate commands

All run from the worktree root.

GW (web suite):
```sh
export NEXT_TELEMETRY_DISABLED=1; cd web && pnpm install --frozen-lockfile && pnpm lint && pnpm typecheck && pnpm test && pnpm build
```

GB (backend, variant (a) phase 4 only):
```sh
uv sync --locked && uv run ruff check . && uv run mypy src ops tests && uv run pytest tests/api -m "not postgres and not live"
```
plus, when a local Postgres 17 is reachable (`CI=true` turns a missing database into a failure, not a skip; the fallback DSN is the one in `tests/conftest.py`):
```sh
CI=true BUREAU_TEST_ADMIN_DATABASE_URL="${BUREAU_TEST_ADMIN_DATABASE_URL:-postgresql://postgres:postgres@127.0.0.1:55432/postgres}" uv run pytest tests/api/test_ops_routing.py -v
```
If no local Postgres is available, the gate records "AC-18 open: proven by PR `verify` only", and Phase 5 may not mark the PR ready until `verify` is green on the exact head. A skipped run never counts as green.

Phase gates:

| Phase | Commands | Guards |
|---|---|---|
| 1 | GW, then the rewrite check | G1, G2, G3, G4, G5, G6, G7 |
| 2 | GW, then the start smoke | G1, G2, G3, G4, G5, G6, G7 |
| 3 | GW | G1, G2, G3, G4, G5, G6, G7 |
| 4 (a) | GB after 07 and before 08; then GW, start smoke, rewrite check, real-API check after 08 | G1-route, G1a, G1b, G2, G3, G4, G5, G6, G7-route |
| 4 (b) | GW, start smoke, rewrite check, real-API check | G1, G2, G3, G4, G5, G6, G7 |
| 5 | GW, GB (a) | Phase 4 set for the variant, plus G8 |

## Canonical guard list

Each guard is one line, run from the worktree root, with no secret, no network and no install. Exit 0 = pass. All use the literal base `b1f7f6155b39afbd7e68d0f8e9bb0bc1ec104211` and read the committed `HEAD`; G6 makes sure nothing uncommitted is left out. If the branch is ever rebased, the Conductor updates the base in the run plan's guards to the new merge-base before the next gate.

G1 `backend-frozen`:
```sh
git diff --quiet b1f7f6155b39afbd7e68d0f8e9bb0bc1ec104211 HEAD -- src migrations tests ops pyproject.toml uv.lock
```

G1-route `backend-frozen-except-route`:
```sh
git diff --quiet b1f7f6155b39afbd7e68d0f8e9bb0bc1ec104211 HEAD -- src migrations tests ops pyproject.toml uv.lock ':(exclude)src/bureau/services/ops.py' ':(exclude)src/bureau/api/serializers.py' ':(exclude)src/bureau/api/app.py' ':(exclude)tests/api/test_ops_routing.py'
```

G1a `route-additive`:
```sh
python3 -c 'import subprocess,sys;d=subprocess.run(["git","diff","-U0","--no-renames","b1f7f6155b39afbd7e68d0f8e9bb0bc1ec104211","HEAD","--","src/bureau/services/ops.py","src/bureau/api/serializers.py","src/bureau/api/app.py"],capture_output=True,text=True,check=True).stdout;ok="-from bureau.models import HealthProbe, HostMetrics, OpsSnapshot, ProbeOutcome";bad=[l for l in d.splitlines() if l.startswith("-") and not l.startswith("--- ") and l!=ok];print("\n".join(bad));sys.exit(1 if bad else 0)'
```

G1b `route-test-present`:
```sh
git cat-file -e HEAD:tests/api/test_ops_routing.py
```

G2 `web-pins-exact`:
```sh
node -e 'const p=JSON.parse(require("child_process").execFileSync("git",["show","HEAD:web/package.json"]));const w={dependencies:{next:"16.4.6",react:"19.3.0","react-dom":"19.3.0","markdown-it":"15.2.2"},devDependencies:{"eslint-config-next":"16.4.6",tailwindcss:"4.3.3","@tailwindcss/postcss":"4.3.3",typescript:"5.9.3",eslint:"9.39.5",vitest:"5.1.2",vite:"8.4.6","@vitejs/plugin-react":"6.4.0",jsdom:"31.3.0","@testing-library/react":"16.3.3","@testing-library/dom":"10.4.2","@types/react":"19.3.4","@types/react-dom":"19.3.0","@types/node":"24.19.5"}};const bad=[];for(const s of Object.keys(w)){const a=p[s]||{};for(const k of new Set([...Object.keys(a),...Object.keys(w[s])]))if(a[k]!==w[s][k])bad.push(s+" "+k+": "+a[k]+" (want "+w[s][k]+")")}for(const s of ["peerDependencies","optionalDependencies","bundleDependencies","bundledDependencies","overrides","resolutions"])if(p[s])bad.push("unexpected "+s);if(p.pnpm&&p.pnpm.overrides)bad.push("unexpected pnpm.overrides");if(p.packageManager!=="pnpm@9.15.9")bad.push("packageManager: "+p.packageManager);if(bad.length){console.error(bad.join("\n"));process.exit(1)}'
```

G3 `verify-job-unchanged`:
```sh
python3 -c 'import re,subprocess,sys;g=lambda r:subprocess.run(["git","show",r+":.github/workflows/ci.yml"],capture_output=True,check=True).stdout;b=g("b1f7f6155b39afbd7e68d0f8e9bb0bc1ec104211");n=g("HEAD");t=n[len(b):].decode();ok=n.startswith(b) and re.match(r"\n?  web:\n",t) is not None and re.findall(r"(?m)^ {0,2}\S",t)==["  w"] and re.search(r"(?m)^    runs-on: ubuntu-latest$",t) is not None and "self-hosted" not in t;sys.exit(0 if ok else 1)'
```

G4 `cleanroom` (the lockfile is excluded):
```sh
python3 -c 'import subprocess,sys;r=subprocess.run(["git","grep","-nIE","-e","claude[.]ai","-e","/U[s]ers/","-e","/home/[a-z]","-e","[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+([.][A-Za-z0-9-]+)*[.][A-Za-z]{2,}([^A-Za-z0-9-]|$)","-e","(^|[^0-9.])(10([.][0-9]{1,3}){3}|192[.]168([.][0-9]{1,3}){2}|172[.](1[6-9]|2[0-9]|3[01])([.][0-9]{1,3}){2})([^0-9]|$)","HEAD","--","web",".github/workflows/ci.yml","docs/build-plan/runs/2c-web-console-and-voice.md","docs/plans/todo/04-web-console-and-voice-intake.md","docs/plans/todo/04-web-console-and-voice-intake","tests/api/test_ops_routing.py","src/bureau/services/ops.py","src/bureau/api/serializers.py","src/bureau/api/app.py",":(exclude)web/pnpm-lock.yaml"],capture_output=True,text=True);r.returncode>1 and sys.exit(2);h=[l for l in r.stdout.splitlines() if "noreply@anthropic.com" not in l];print("\n".join(h));sys.exit(1 if h else 0)'
```

G5 `cleanroom-urls` (adding a host means amending this guard in the run plan first):
```sh
python3 -c 'import re,subprocess,sys;r=subprocess.run(["git","grep","-ohIE","https?://[A-Za-z0-9.-]+","HEAD","--","web",".github/workflows/ci.yml","docs/build-plan/runs/2c-web-console-and-voice.md","docs/plans/todo/04-web-console-and-voice-intake.md","docs/plans/todo/04-web-console-and-voice-intake","tests/api/test_ops_routing.py","src/bureau/services/ops.py","src/bureau/api/serializers.py","src/bureau/api/app.py",":(exclude)web/pnpm-lock.yaml"],capture_output=True,text=True);r.returncode>1 and sys.exit(2);h=sorted({re.sub(r"^.*://","",l) for l in r.stdout.splitlines()});bad=[x for x in h if not re.fullmatch(r"127[.]0[.]0[.]1|localhost|unpkg[.]com|www[.]w3[.]org|([a-z0-9-]+[.])+invalid",x)];print("\n".join(bad));sys.exit(1 if bad else 0)'
```

G6 `tree-clean`:
```sh
test -z "$(git status --porcelain --untracked-files=all)"
```

G7 `allowed-paths`:
```sh
python3 -c 'import fnmatch,subprocess,sys;a=["web/*",".github/workflows/ci.yml","docs/build-plan/runs/2c-web-console-and-voice.md","docs/plans/todo/04-web-console-and-voice-intake.md","docs/plans/todo/04-web-console-and-voice-intake/*"];c=subprocess.run(["git","diff","--no-renames","--name-only","b1f7f6155b39afbd7e68d0f8e9bb0bc1ec104211","HEAD"],capture_output=True,text=True,check=True).stdout.split("\n");bad=[p for p in c if p and not any(fnmatch.fnmatchcase(p,g) for g in a)];print("\n".join(bad));sys.exit(1 if bad else 0)'
```

G7-route `allowed-paths-route`:
```sh
python3 -c 'import fnmatch,subprocess,sys;a=["web/*",".github/workflows/ci.yml","docs/build-plan/runs/2c-web-console-and-voice.md","docs/plans/todo/04-web-console-and-voice-intake.md","docs/plans/todo/04-web-console-and-voice-intake/*","src/bureau/services/ops.py","src/bureau/api/serializers.py","src/bureau/api/app.py","tests/api/test_ops_routing.py"];c=subprocess.run(["git","diff","--no-renames","--name-only","b1f7f6155b39afbd7e68d0f8e9bb0bc1ec104211","HEAD"],capture_output=True,text=True,check=True).stdout.split("\n");bad=[p for p in c if p and not any(fnmatch.fnmatchcase(p,g) for g in a)];print("\n".join(bad));sys.exit(1 if bad else 0)'
```

G8 `cleanroom-commits` (Phase 5):
```sh
python3 -c 'import re,subprocess,sys;t=subprocess.run(["git","log","--format=%B","b1f7f6155b39afbd7e68d0f8e9bb0bc1ec104211..HEAD"],capture_output=True,text=True,check=True).stdout;p=re.compile(r"claude[.]ai|/U[s]ers/|/home/[a-z]|[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+([.][A-Za-z0-9-]+)*[.][A-Za-z]{2,}(?![A-Za-z0-9-])|(?<![0-9.])(10([.][0-9]{1,3}){3}|192[.]168([.][0-9]{1,3}){2}|172[.](1[6-9]|2[0-9]|3[01])([.][0-9]{1,3}){2})(?![0-9])");h=[l for l in t.splitlines() if p.search(l) and "noreply@anthropic.com" not in l];print("\n".join(h));sys.exit(1 if h else 0)'
```

## Start smoke (Phase 2 and Phase 4 gates, AC-20)

Run from the worktree root after GW, which built `web/.next`. Loopback only, no network, kills only the process it started. The voice trigger sits in the closed drawer, so the smoke checks the `voiceAgentId` prop value in the served payload, which proves the env var is read at start, not at build.

```sh
set -eu
PATH=/usr/bin:/bin:$PATH
export NEXT_TELEMETRY_DISABLED=1
cd web
tmp=$(mktemp -d)
free_port() { python3 -c 'import socket;s=socket.socket();s.bind(("127.0.0.1",0));print(s.getsockname()[1]);s.close()'; }
wait_up() { i=0; until curl -fsS -o /dev/null "$1" || [ "$i" -ge 120 ]; do i=$((i+1)); sleep 0.5; done; }
smoke() {
  port=$(free_port)
  BUREAU_ELEVENLABS_AGENT_ID="$1" node node_modules/next/dist/bin/next start -H 127.0.0.1 -p "$port" >"$tmp/start-$2.log" 2>&1 &
  srv=$!
  wait_up "http://127.0.0.1:$port/"
  code=$(curl -s -o "$tmp/page-$2.html" -w '%{http_code}' "http://127.0.0.1:$port/" || true)
  kill "$srv"; wait "$srv" 2>/dev/null || true
  [ "$code" = 200 ] || { echo "GET / returned $code"; exit 1; }
  if grep -qF 'convai-widget-embed' "$tmp/page-$2.html"; then echo "widget referenced in HTML"; exit 1; fi
  if grep -qF 'smoke-agent-id' "$tmp/page-$2.html"; then found=yes; else found=no; fi
  [ "$found" = "$2" ] || { echo "agent id in payload=$found, expected $2"; exit 1; }
}
smoke smoke-agent-id yes
smoke '' no
echo "start smoke ok"
```

## Rewrite check (Phase 1 and Phase 4)

A-3: the dev rewrite forwards `Authorization`. Loopback only; starts a throwaway echo server and `next dev`, and kills both by their own PIDs. If it fails, A-3 is false: report it and raise it as a checkpoint issue. Do not patch around it with a Next-side proxy.

```sh
set -eu
PATH=/usr/bin:/bin:$PATH
export NEXT_TELEMETRY_DISABLED=1
cd web
tmp=$(mktemp -d)
free_port() { python3 -c 'import socket;s=socket.socket();s.bind(("127.0.0.1",0));print(s.getsockname()[1]);s.close()'; }
wait_up() { i=0; until curl -fsS -o /dev/null "$1" || [ "$i" -ge 120 ]; do i=$((i+1)); sleep 0.5; done; }
echo_port=$(free_port); dev_port=$(free_port)
node -e 'require("http").createServer((q,s)=>{s.setHeader("content-type","application/json");s.end(JSON.stringify({auth:q.headers.authorization||null,path:q.url}))}).listen(Number(process.argv[1]),"127.0.0.1")' "$echo_port" &
echo_pid=$!
BUREAU_API_ORIGIN="http://127.0.0.1:$echo_port" node node_modules/next/dist/bin/next dev -H 127.0.0.1 -p "$dev_port" >"$tmp/dev.log" 2>&1 &
dev_pid=$!
wait_up "http://127.0.0.1:$dev_port/v1/health"
body=$(curl -s -H 'Authorization: Bearer smoke-token' "http://127.0.0.1:$dev_port/v1/health" || true)
kill "$dev_pid" "$echo_pid"; wait "$dev_pid" "$echo_pid" 2>/dev/null || true
case "$body" in *'"auth":"Bearer smoke-token"'*'"path":"/v1/health"'*) echo "dev smoke ok";; *) echo "rewrite check failed: $body"; exit 1;; esac
```

## Non-negotiable gotchas

- **Public repo.** No personal path, email, private IP, session link or real hostname in any tracked file, test or commit message. Fixtures are invented (`acme-org/atlas-service`, `*.invalid`). No documentation URLs in `web/`: name outside docs in plain text. A URL whose host is followed directly by a period fails G5.
- **Backend is frozen** except the four route files under variant (a). Nothing under `migrations/` or `src/bureau/repositories/` changes under either variant.
- **Thin client.** `web/` recomputes nothing the API answers: no sums of token counters, no open-gate count from loaded rows, no slot-completeness logic, no option lists, no diffs.
- **No dependency** beyond the table in prompt 01.
- **Static scan.** Under `web/src`, tests and comments included, the text `localStorage`, `sessionStorage` or `document.cookie` anywhere, and `fetch(` outside `web/src/lib/api/`, fail the suite. That includes names such as `refetch(`: call it `refresh`.
- **The static scan also covers `web/tests`** for two things, comments included: the text `NEXT_PUBLIC_` and any JWT-shaped literal fail the suite under both `web/src` and `web/tests`. Do not write that prefix even to say it is banned.
- **The prompts win over the `react-nextjs` skill** where they differ: no server-component data fetching, no server actions, no `next/font`, no `next/image`, and no LDRS or other loader library (the loader is CSS only).
- **Never load ElevenLabs** in a build, lint, typecheck or test step. No account, agent or API call.
- **No paid calls, no deploy, nothing on Vercel.** `NEXT_TELEMETRY_DISABLED=1` wherever `next` runs.

## Coupling seams

- **07 ↔ 08 (variant (a) only).** Contract: `GET /v1/ops/routing` returns `{"routing_tiers":[{runtime,tier,model_slug}], "role_policies":[{role_key,default_tier,fresh_context_required,floor_tier}], "escalation_rungs":[{runtime,bounce_no,target_tier}]}`, sorted by runtime, then tier rank (cheap, standard, strong, frontier, escalated), `role_key` and `(runtime, bounce_no)`. Phase lock after 07 is accepted and before 08 starts: GB green, or AC-18 recorded as proven by PR `verify` only.

All other prompts are one coder (The Mage), so there is no other cross-coder seam.

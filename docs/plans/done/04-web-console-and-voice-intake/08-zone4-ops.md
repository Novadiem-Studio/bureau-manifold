# 08 — web: ops telemetry, health probes and routing panel (chunk C4)

Coder: The Mage (model tier strong, `opus`; agent type `bureau-web-specialist`; skills `novadiem-engineering` + `react-nextjs`)
Execution-profile: role-default
Plan: `../04-web-console-and-voice-intake.md` chunk C4. Run plan Phase 4. Consumes `getTelemetry`, `listProbes`, `upsertProbe`, `runProbes`, `deleteProbe` (prompt 01), `usePoll` (prompt 02), and under variant (a) the route from prompt 07.
ACs proven: AC-14, AC-19, AC-24, AC-25(v).
Reviewability: `web/src/components/ops/`, `Console.tsx`, one test file and fixtures; under variant (a) also `web/src/lib/api/{types,endpoints}.ts`. No new dependency. Stop before any backend file.

**The dispatch states the route variant.** Do the common steps, then exactly one of the two variant sections. If no variant is stated, stop and ask.

Read first: `00-index.md` in this folder, sections "Precedence" and "Non-negotiable gotchas". They apply to this prompt.

## Do (both variants)

1. `web/src/components/ops/OpsPanel.tsx`: Zone 4. Shows `queue.pending_jobs` and every `host.*` field (`load_avg_1m`, `load_avg_5m`, `load_avg_15m`, `cpu_count`, `cgroup_memory_current_bytes`, `cgroup_memory_max_bytes`, `cgroup_cpu_quota_cores`) as returned; a `null` shows "n/a", never 0. Poll telemetry with `usePoll` every `TELEMETRY_POLL_MS`. Loading and error states.
2. `ProbeCards.tsx`: one card per probe from `listProbes` (slug, display name, target URL as plain text, expected status, enabled, last checked, outcome, status, latency, error class), with enable/disable and delete controls, and a panel-level "Run now". Empty state when `probes` is `[]`; skeletons while loading; `DelayedLoader` for a running action; refresh after each action.
3. `ProbeForm.tsx`: add a probe (`slug`, `display_name`, `target_url`, `expected_status`, `enabled`). A 400 `invalid_request` shows the mapped message.
4. Toggle is `upsertProbe` with exactly the probe's own `slug`, `display_name`, `target_url`, `expected_status` and `enabled` flipped.
5. A 403 `{"error":"probes_disabled"}` shows an open-mode notice and disables add, toggle and run for the rest of the session. Delete stays enabled.
6. `web/src/components/Console.tsx`: mount the panel in Zone 4.
7. `web/src/components/ops/__tests__/ops.test.tsx` (AC-14, AC-19, AC-24, AC-25(v)): method, path and body for add, toggle, run and delete; the 403 notice and disabled controls; telemetry values including a fixture with `null` fields showing "n/a" for each; the empty probe state; and the routing assertions of your variant.

## Variant (a) only (prompt 07 was run)

8a. In `web/src/lib/api/types.ts` add `RoutingPolicy` and in `endpoints.ts` add `getRoutingPolicy()` for `GET /v1/ops/routing`. Contract from prompt 07 (check it against `serialize_routing_policy` in `src/bureau/api/serializers.py`):
    - `routing_tiers: {runtime, tier, model_slug}[]`
    - `role_policies: {role_key, default_tier, fresh_context_required, floor_tier}[]`
    - `escalation_rungs: {runtime, bounce_no, target_tier}[]`
9a. `web/src/components/ops/RoutingPanel.tsx`: three read-only tables in the order the API sends, with loading, empty and error states. No editing controls, no client re-sorting.
10a. Test: the three tables render from the fixture response of that route.

## Variant (b) only (prompt 07 was skipped)

8b. `web/src/components/ops/RoutingPanel.tsx`: render the fixed notice "Routing policy view is not available yet". No request, no type, no endpoint function, no invented data.
9b. Test: the notice renders and the request log holds no request for `/v1/ops/routing`.

## Checkpoint (phase 4 integration gate)

Seams under test: ops panel rendered behavior and request log, routing panel of the chosen variant. Load `docs/conventions/tdd-seams.md` from the Bureau install and mutation-verify these before handoff (for example: show 0 for a null host field, omit `target_url` from the toggle body, leave add enabled after a 403).

1. GW:

```sh
export NEXT_TELEMETRY_DISABLED=1; cd web && pnpm install --frozen-lockfile && pnpm lint && pnpm typecheck && pnpm test && pnpm build
```

The Conductor then runs the start smoke, the rewrite check and the real-API check (`00-index.md`, "Conductor-only steps").

2. Stage named paths under `web/`, commit, then run the guards of **your variant** from the worktree root. All exit 0. G2 to G5 are the same in both; G6 runs last.

### Variant (a) guards: G1-route, G1a, G1b, G2, G3, G4, G5, G7-route, G6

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
G7-route `allowed-paths-route`:
```sh
python3 -c 'import fnmatch,subprocess,sys;a=["web/*",".github/workflows/ci.yml","docs/build-plan/runs/2c-web-console-and-voice.md","docs/plans/todo/04-web-console-and-voice-intake.md","docs/plans/todo/04-web-console-and-voice-intake/*","src/bureau/services/ops.py","src/bureau/api/serializers.py","src/bureau/api/app.py","tests/api/test_ops_routing.py"];c=subprocess.run(["git","diff","--no-renames","--name-only","b1f7f6155b39afbd7e68d0f8e9bb0bc1ec104211","HEAD"],capture_output=True,text=True,check=True).stdout.split("\n");bad=[p for p in c if p and not any(fnmatch.fnmatchcase(p,g) for g in a)];print("\n".join(bad));sys.exit(1 if bad else 0)'
```

### Variant (b) guards: G1, G2, G3, G4, G5, G7, G6

G1 `backend-frozen`:
```sh
git diff --quiet b1f7f6155b39afbd7e68d0f8e9bb0bc1ec104211 HEAD -- src migrations tests ops pyproject.toml uv.lock
```
G7 `allowed-paths`:
```sh
python3 -c 'import fnmatch,subprocess,sys;a=["web/*",".github/workflows/ci.yml","docs/build-plan/runs/2c-web-console-and-voice.md","docs/plans/todo/04-web-console-and-voice-intake.md","docs/plans/todo/04-web-console-and-voice-intake/*"];c=subprocess.run(["git","diff","--no-renames","--name-only","b1f7f6155b39afbd7e68d0f8e9bb0bc1ec104211","HEAD"],capture_output=True,text=True,check=True).stdout.split("\n");bad=[p for p in c if p and not any(fnmatch.fnmatchcase(p,g) for g in a)];print("\n".join(bad));sys.exit(1 if bad else 0)'
```

### Both variants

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
G6 `tree-clean` (run last):
```sh
test -z "$(git status --porcelain --untracked-files=all)"
```

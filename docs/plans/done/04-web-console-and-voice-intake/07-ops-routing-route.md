# 07 — backend: `GET /v1/ops/routing` (chunk C4a)

> **Variant (a) only: skip under (b).** Under variant (b) this prompt is not dispatched and no backend file changes.

Coder: The Systemsmith (model tier strong, `opus`; agent type `bureau-specialist`; skill `novadiem-engineering`)
Execution-profile: role-default
Plan: `../04-web-console-and-voice-intake.md` chunk C4 (routing data source). Run plan Phase 4. Analog to mirror: `list_probes` in `src/bureau/services/ops.py`, the `get_telemetry` route in `src/bureau/api/app.py`, and the setup in `tests/api/test_ops_api.py`.
ACs proven: AC-18; with the guards, the variant (a) half of AC-4.
Reviewability: exactly four files: `src/bureau/services/ops.py`, `src/bureau/api/serializers.py`, `src/bureau/api/app.py` (all additive) and new `tests/api/test_ops_routing.py`. Stop if a fifth file seems needed; nothing under `src/bureau/repositories/` or `migrations/` changes.

Before you start, the Conductor must have widened the run's allowed paths to these four files.

This route is a contract that prompt 08 consumes:

```json
{"routing_tiers": [{"runtime": "str", "tier": "str", "model_slug": "str"}],
 "role_policies": [{"role_key": "str", "default_tier": "str", "fresh_context_required": "bool", "floor_tier": "str"}],
 "escalation_rungs": [{"runtime": "str", "bounce_no": "int", "target_tier": "str"}]}
```

Read first: `00-index.md` in this folder, sections "Precedence" and "Non-negotiable gotchas". They apply to this prompt.

## Do

1. `src/bureau/services/ops.py`: add `routing_policy(store: Store) -> RoutingPolicySnapshot`, a passthrough to `store.get_routing_snapshot()` (already on the `Store` protocol and in Postgres). The only existing line you may rewrite is `from bureau.models import HealthProbe, HostMetrics, OpsSnapshot, ProbeOutcome`, which gains `RoutingPolicySnapshot` after `ProbeOutcome` (ruff isort order). Keep it on one line: it is exactly 100 characters, the line limit.
2. `src/bureau/api/serializers.py`, **insert only**: add `RoutingPolicySnapshot,` inside the existing parenthesized `from bureau.models import (...)` block, between `Project,` and `Run,` (ruff isort order), and add `serialize_routing_policy(snapshot)` between `serialize_project` and `serialize_run`. The snapshot (`src/bureau/models.py`) has `tier_models` keyed by `(runtime, tier)`, `roles` keyed by role key, and `escalation_rungs` keyed by `(runtime, bounce_no)`. The queries have no `order by`, so sort: tiers by `(runtime, tier)`, roles by `role_key`, rungs by `(runtime, bounce_no)`.
3. `src/bureau/api/app.py`, **insert only**: add `serialize_routing_policy,` inside the parenthesized serializers import, between `serialize_project,` and `serialize_run,` (ruff isort order), and `@app.get("/v1/ops/routing")` after `get_telemetry`, with no `require_probe_fetch` dependency (it is read-only and answers in open mode). Do not add `from __future__ import annotations`.
4. Do not run a formatter over those three files: guard G1a fails on any deleted or reflowed line other than the one import line.
5. `tests/api/test_ops_routing.py`, `pytestmark = pytest.mark.postgres`, using the `store` fixture from `tests/conftest.py`, `create_app(store, auth=...)` with an invented `AuthConfig` and `bearer_headers` from `tests/api/_auth_tokens.py`, base URL on a `*.invalid` host:
   - with a bearer: 200; lists of length 10, 12 and 4 (the seed in `migrations/0001_initial.sql`), each sorted as above, with the field names in the contract;
   - auth configured, no bearer: 401;
   - `auth=None`: 200.
   Mirror only the setup from `test_ops_api.py`. Do **not** copy its `BAD_URL` constant or any user-and-password URL: guard G4 reads this file and treats that shape as an email address.
6. No existing test is edited. `tests/api/test_api_entrypoint.py` enumerates the app's routes itself, so the new route is covered by the bearer test.

## Checkpoint (green before 08)

Seams under test: `GET /v1/ops/routing` (response shape and order, auth and open-mode behavior). Load `docs/conventions/tdd-seams.md` from the Bureau install and mutation-verify these before handoff (for example: remove one sort, add the probe-fetch dependency). Without a local Postgres these tests skip, so the mutation check cannot run: say so in the handoff and report the seam as unverified.

1. GB:

```sh
uv sync --locked && uv run ruff check . && uv run mypy src ops tests && uv run pytest tests/api -m "not postgres and not live"
```
plus, when a local Postgres 17 is reachable:
```sh
CI=true BUREAU_TEST_ADMIN_DATABASE_URL="${BUREAU_TEST_ADMIN_DATABASE_URL:-postgresql://postgres:postgres@127.0.0.1:55432/postgres}" uv run pytest tests/api/test_ops_routing.py -v
```
If none is reachable, report "AC-18 open: proven by PR `verify` only". A skipped run is not green.

2. Stage exactly the four files by path, commit, then run the guards from the worktree root. All exit 0.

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
G4 `cleanroom`:
```sh
python3 -c 'import subprocess,sys;r=subprocess.run(["git","grep","-nIE","-e","claude[.]ai","-e","/U[s]ers/","-e","/home/[a-z]","-e","[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+([.][A-Za-z0-9-]+)*[.][A-Za-z]{2,}([^A-Za-z0-9-]|$)","-e","(^|[^0-9.])(10([.][0-9]{1,3}){3}|192[.]168([.][0-9]{1,3}){2}|172[.](1[6-9]|2[0-9]|3[01])([.][0-9]{1,3}){2})([^0-9]|$)","HEAD","--","web",".github/workflows/ci.yml","docs/build-plan/runs/2c-web-console-and-voice.md","docs/plans/todo/04-web-console-and-voice-intake.md","docs/plans/todo/04-web-console-and-voice-intake","tests/api/test_ops_routing.py","src/bureau/services/ops.py","src/bureau/api/serializers.py","src/bureau/api/app.py",":(exclude)web/pnpm-lock.yaml"],capture_output=True,text=True);r.returncode>1 and sys.exit(2);h=[l for l in r.stdout.splitlines() if "noreply@anthropic.com" not in l];print("\n".join(h));sys.exit(1 if h else 0)'
```
G5 `cleanroom-urls`:
```sh
python3 -c 'import re,subprocess,sys;r=subprocess.run(["git","grep","-ohIE","https?://[A-Za-z0-9.-]+","HEAD","--","web",".github/workflows/ci.yml","docs/build-plan/runs/2c-web-console-and-voice.md","docs/plans/todo/04-web-console-and-voice-intake.md","docs/plans/todo/04-web-console-and-voice-intake","tests/api/test_ops_routing.py","src/bureau/services/ops.py","src/bureau/api/serializers.py","src/bureau/api/app.py",":(exclude)web/pnpm-lock.yaml"],capture_output=True,text=True);r.returncode>1 and sys.exit(2);h=sorted({re.sub(r"^.*://","",l) for l in r.stdout.splitlines()});bad=[x for x in h if not re.fullmatch(r"127[.]0[.]0[.]1|localhost|unpkg[.]com|www[.]w3[.]org|([a-z0-9-]+[.])+invalid",x)];print("\n".join(bad));sys.exit(1 if bad else 0)'
```
G7-route `allowed-paths-route`:
```sh
python3 -c 'import fnmatch,subprocess,sys;a=["web/*",".github/workflows/ci.yml","docs/build-plan/runs/2c-web-console-and-voice.md","docs/plans/todo/04-web-console-and-voice-intake.md","docs/plans/todo/04-web-console-and-voice-intake/*","src/bureau/services/ops.py","src/bureau/api/serializers.py","src/bureau/api/app.py","tests/api/test_ops_routing.py"];c=subprocess.run(["git","diff","--no-renames","--name-only","b1f7f6155b39afbd7e68d0f8e9bb0bc1ec104211","HEAD"],capture_output=True,text=True,check=True).stdout.split("\n");bad=[p for p in c if p and not any(fnmatch.fnmatchcase(p,g) for g in a)];print("\n".join(bad));sys.exit(1 if bad else 0)'
```
G6 `tree-clean` (run last):
```sh
test -z "$(git status --porcelain --untracked-files=all)"
```

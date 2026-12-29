# Manifold web console

The operator console for the Manifold control plane. It is a thin client: every number, list and
decision it shows comes from the `/v1` API, and the browser holds nothing but an in-memory bearer.

## Run it

Node 24 and pnpm 9.15.9 (from corepack, which reads `packageManager` in `package.json`):

```sh
corepack enable
cd web
pnpm install --frozen-lockfile
pnpm dev
```

`pnpm dev` serves the console on port 3000 and forwards every `/v1/...` request to the API at
`BUREAU_API_ORIGIN` (default `http://127.0.0.1:8000`). Copy `.env.example` to `.env.local` to change
it. Checks: `pnpm lint`, `pnpm typecheck`, `pnpm test`, `pnpm build`.

Set `NEXT_TELEMETRY_DISABLED=1` wherever `next` runs.

## Bearer tokens

When the API runs in open mode, the console never asks for a token and sends none.

When the API has auth configured, the first request it refuses with 401 opens a token dialog. Mint
a development bearer from the repository root with the same `BUREAU_AUTH_*` and
`BUREAU_JWT_SECRET` values the API runs with:

```sh
.venv/bin/python -m ops.dev_token
```

The token lasts 15 minutes. The console keeps it in memory only, so a reload or an expiry (the
next 401) opens the dialog again.

## Production

`next start` serves the console but does not forward `/v1`. A reverse proxy in front must route
`/v1` to the API on the same origin; that packaging lands in a later run.

## Voice interview (operator setup, outside this repo)

Voice intake is off unless `BUREAU_ELEVENLABS_AGENT_ID` is set when the server starts. The agent
itself is configured in the ElevenLabs dashboard, not here (see the ElevenLabs Conversational AI
documentation):

- Make the agent public, and restrict it to the console's own origin.
- Use the Manifold bare-root MCP server as its tool source, with a bearer that outlives a call.
- Write the agent prompt so it passes the dynamic variable `{{run_slug}}` as the `run_slug` tool
  argument.
- Set the MCP tool allowlist to **exactly** `guide_get`, `interview_answer` and
  `interview_finish`. With no other tool, the agent can never ratify its own spec or start a
  build; ratification stays a written step in the console.

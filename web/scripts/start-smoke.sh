#!/bin/sh
# Start smoke (AC-20): serves the built .next with and without BUREAU_ELEVENLABS_AGENT_ID and
# checks the agent id reaches the page only when set at start. Run from web/ after `pnpm build`.
# Loopback only; kills only the processes it started.
set -eu
# Resolve node from the caller's PATH (setup-node's Node 24 in CI) before system tools go first.
node_bin=$(command -v node)
PATH=/usr/bin:/bin:$PATH
export NEXT_TELEMETRY_DISABLED=1
tmp=$(mktemp -d)
free_port() { python3 -c 'import socket;s=socket.socket();s.bind(("127.0.0.1",0));print(s.getsockname()[1]);s.close()'; }
wait_up() { i=0; until curl -fsS -o /dev/null "$1" || [ "$i" -ge 120 ]; do i=$((i+1)); sleep 0.5; done; }
smoke() {
  port=$(free_port)
  BUREAU_ELEVENLABS_AGENT_ID="$1" "$node_bin" node_modules/next/dist/bin/next start -H 127.0.0.1 -p "$port" >"$tmp/start-$2.log" 2>&1 &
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

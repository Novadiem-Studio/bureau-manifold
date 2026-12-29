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
srv=""
# On any exit: stop the server this script started (if still running) and remove the temp dir.
cleanup() { if [ -n "$srv" ]; then kill "$srv" 2>/dev/null || true; fi; rm -rf "$tmp"; }
trap cleanup EXIT
trap 'exit 1' INT TERM
# fail <message> <log>...: print the message and each log, then exit 1.
fail() { msg=$1; shift; echo "$msg"; for log in "$@"; do echo "--- $(basename "$log")"; cat "$log" 2>/dev/null || true; done; exit 1; }
free_port() { python3 -c 'import socket;s=socket.socket();s.bind(("127.0.0.1",0));print(s.getsockname()[1]);s.close()'; }
wait_up() { i=0; until curl -fsS -o /dev/null "$1" || [ "$i" -ge 120 ]; do i=$((i+1)); sleep 0.5; done; }
smoke() {
  port=$(free_port)
  BUREAU_ELEVENLABS_AGENT_ID="$1" "$node_bin" node_modules/next/dist/bin/next start -H 127.0.0.1 -p "$port" >"$tmp/start-$2.log" 2>&1 &
  srv=$!
  wait_up "http://127.0.0.1:$port/"
  code=$(curl -s -o "$tmp/page-$2.html" -w '%{http_code}' "http://127.0.0.1:$port/" || true)
  kill "$srv" 2>/dev/null || true; wait "$srv" 2>/dev/null || true
  srv=""
  [ "$code" = 200 ] || fail "GET / returned $code" "$tmp/start-$2.log"
  if grep -qF 'convai-widget-embed' "$tmp/page-$2.html"; then fail "widget referenced in HTML" "$tmp/start-$2.log"; fi
  if grep -qF 'smoke-agent-id' "$tmp/page-$2.html"; then found=yes; else found=no; fi
  [ "$found" = "$2" ] || fail "agent id in payload=$found, expected $2" "$tmp/start-$2.log"
}
smoke smoke-agent-id yes
smoke '' no
echo "start smoke ok"

#!/bin/sh
# Rewrite check (A-3): `next dev` forwards /v1 with the Authorization header intact.
# Run from web/.
# Loopback only; kills only the processes it started.
set -eu
# Resolve node from the caller's PATH (setup-node's Node 24 in CI) before system tools go first.
node_bin=$(command -v node)
PATH=/usr/bin:/bin:$PATH
export NEXT_TELEMETRY_DISABLED=1
tmp=$(mktemp -d)
echo_pid=""
dev_pid=""
# On any exit: stop the servers this script started (if still running) and remove the temp dir.
cleanup() {
  for pid in $dev_pid $echo_pid; do kill "$pid" 2>/dev/null || true; done
  rm -rf "$tmp"
}
trap cleanup EXIT
trap 'exit 1' INT TERM
# fail <message> <log>...: print the message and each log, then exit 1.
fail() { msg=$1; shift; echo "$msg"; for log in "$@"; do echo "--- $(basename "$log")"; cat "$log" 2>/dev/null || true; done; exit 1; }
free_port() { python3 -c 'import socket;s=socket.socket();s.bind(("127.0.0.1",0));print(s.getsockname()[1]);s.close()'; }
wait_up() { i=0; until curl -fsS -o /dev/null "$1" || [ "$i" -ge 120 ]; do i=$((i+1)); sleep 0.5; done; }
echo_port=$(free_port); dev_port=$(free_port)
"$node_bin" -e 'require("http").createServer((q,s)=>{s.setHeader("content-type","application/json");s.end(JSON.stringify({auth:q.headers.authorization||null,path:q.url}))}).listen(Number(process.argv[1]),"127.0.0.1")' "$echo_port" >"$tmp/echo.log" 2>&1 &
echo_pid=$!
BUREAU_API_ORIGIN="http://127.0.0.1:$echo_port" "$node_bin" node_modules/next/dist/bin/next dev -H 127.0.0.1 -p "$dev_port" >"$tmp/dev.log" 2>&1 &
dev_pid=$!
wait_up "http://127.0.0.1:$dev_port/v1/health"
body=$(curl -s -H 'Authorization: Bearer smoke-token' "http://127.0.0.1:$dev_port/v1/health" || true)
kill "$dev_pid" "$echo_pid" 2>/dev/null || true; wait "$dev_pid" "$echo_pid" 2>/dev/null || true
dev_pid=""; echo_pid=""
case "$body" in
  *'"auth":"Bearer smoke-token"'*'"path":"/v1/health"'*) echo "dev smoke ok" ;;
  *) fail "rewrite check failed: $body" "$tmp/dev.log" "$tmp/echo.log" ;;
esac

#!/bin/bash
# Self-test: launch a throwaway, isolated Edge instance (temp profile, port 9223,
# about:blank) by calling the Edge BINARY directly (so --remote-debugging-port
# is honored), poll the port until ready, then validate WS+CDP. Closes it via
# CDP Browser.close. Does NOT touch your real Edge or your login.
set -e
DIR="$(cd "$(dirname "$0")" && pwd)"
TMP="/tmp/uooc_selftest_profile"
PORT=9223
EDGE="/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge"
rm -rf "$TMP"
echo "launching throwaway Edge (binary direct, port $PORT, temp profile)..."
"$EDGE" \
  --remote-debugging-port=$PORT \
  --remote-allow-origins=http://localhost \
  --user-data-dir="$TMP" \
  --no-sandbox --disable-gpu --disable-dev-shm-usage \
  --no-first-run --no-default-browser-check \
  about:blank >/tmp/uooc_edge_selftest.log 2>&1 &
EDGE_PID=$!
echo "   edge pid: $EDGE_PID"

echo "polling debug port..."
ready=0
for i in $(seq 1 25); do
  if curl -s "http://127.0.0.1:$PORT/json/version" >/dev/null 2>&1; then
    ready=1; echo "   port up after ${i}s"; break
  fi
  sleep 1
done
if [ "$ready" != "1" ]; then
  echo "   [FAIL] port $PORT never came up"
  echo "   --- edge log tail ---"
  tail -5 /tmp/uooc_edge_selftest.log 2>/dev/null || true
  exit 1
fi

python3 "$DIR/selftest.py"
rc=$?
echo "selftest exit code: $rc"
exit $rc

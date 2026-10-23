#!/bin/bash
# Stop the background driver (does NOT close your Edge).
DIR="$(cd "$(dirname "$0")" && pwd)"
if [ -f "$DIR/driver.pid" ]; then
  PID=$(cat "$DIR/driver.pid")
  if kill -0 "$PID" 2>/dev/null; then
    kill "$PID" && echo "stopped driver (pid $PID)"
  else
    echo "driver not running (stale pid $PID)"
  fi
  rm -f "$DIR/driver.pid"
else
  echo "no driver.pid found"
fi

# 一并结束防休眠
if [ -f "$DIR/caffeinate.pid" ]; then
  CPID=$(cat "$DIR/caffeinate.pid")
  kill "$CPID" 2>/dev/null && echo "stopped caffeinate (pid $CPID)"
  rm -f "$DIR/caffeinate.pid"
fi

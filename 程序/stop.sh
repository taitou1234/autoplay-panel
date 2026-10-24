#!/bin/bash
# Stop the background driver (does NOT close your Edge).
DIR="$(cd "$(dirname "$0")" && pwd)"

# 先告诉看板服务这是人工停止：不然它的看护 8 秒一轮把驱动再拉起来，
# 表现为“明明停了，几秒后又活了”（2026-10-24 修复：先下发 /control?cmd=stop，
# 服务不在就写 control.json，驱动自己的 3 秒轮询也能收到）
RC=$(curl -s --max-time 2 -o /dev/null -w '%{http_code}' "http://127.0.0.1:8787/control?cmd=stop" 2>/dev/null)
if [ "$RC" != "200" ]; then
  printf '{"cmd":"stop","ts":%s}' "$(date +%s)" > "$DIR/control.json" 2>/dev/null
fi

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

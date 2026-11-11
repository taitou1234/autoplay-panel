#!/bin/bash
# 一条命令把挂机台拉起来并确认真的起来了。
# 用法：
#   bash 程序/tools/run_serve.sh --no-browser   # 只起看板（AI 会话里只能这样用）
#   bash 程序/tools/run_serve.sh                # 起浏览器 + 看板（只适合你自己在终端里跑）
#
# ⚠ 2026-11-11 实测：从 AI 会话的 Bash 里启动 Edge，命令一结束浏览器就被回收
#   （进程数归 0，9222 拒连），无论用 nohup & 还是 run_in_background 都一样。
#   需要浏览器的场景请双击「一键刷课」（由 Finder 启动，不走会话的进程树）。
# 行为：后台启动 → 轮询端口 → 打印版本；失败时直接给出日志位置和判断方法。
set -u
cd "$(dirname "$0")/.." || exit 1
PORT="${AUTOPLAY_PORT:-8787}"
LOG="/tmp/guaji-serve.log"

if python3 tools/wait_port.py "$PORT" 1 >/dev/null 2>&1; then
  echo "看板已经在跑（端口 ${PORT}），版本：$(curl -s -m 3 "http://127.0.0.1:${PORT}/version" || echo 未知)"
  exit 0
fi

nohup python3 launcher.py "$@" >"$LOG" 2>&1 &
PID=$!
echo "已启动 launcher.py（pid ${PID}），等端口 ${PORT} …"

if python3 tools/wait_port.py "$PORT" 40; then
  echo "版本：$(curl -s -m 3 "http://127.0.0.1:${PORT}/version" || echo 取不到)"
  echo "日志：$LOG"
  exit 0
fi

echo "启动失败。进程是否还活着：$(ps -p ${PID} >/dev/null 2>&1 && echo 是 || echo 否)"
echo "--- 日志末尾 ---"
tail -20 "$LOG"
exit 1

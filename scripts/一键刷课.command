#!/bin/bash
# ============================================================
# 【双击运行】Mac 一键启动 · 与 Windows 一键刷课.bat 同一套逻辑
#   统一入口 launcher.py 负责三件事:调试浏览器 + 看板 + 驱动。
#   启动时会把「优课」和「学习通」两个页面都开好;
#   刷哪家在看板上点平台按钮 —— 驱动自己切过去,不用重启、不用带参数。
#   - 已在跑就不重复起,不打断刷课进度
#   - 看板固定用 Edge 打开(不走 Safari)
#   - 调试浏览器配置: ~/Library/Application Support/autoplay-debug-profile
#     (与 Windows 完全一致;第一次要在这个新窗口里登一次,之后记住)
# ============================================================
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
if [ -d "$SCRIPT_DIR/程序" ]; then
  ROOT="$SCRIPT_DIR"
else
  ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
fi
cd "$ROOT/程序" || { echo "找不到「程序」文件夹: $ROOT/程序"; read -r _; exit 1; }
EPORT=9222
# 注意：本机地址一律加 --noproxy '*' —— 开了系统代理时 curl 会走代理，
# 面板没起来时代理返回 502、curl 退出码仍然是 0，脚本会误判"看板已在运行"。
# 加 -f 让非 2xx 直接算失败（2026-10-25 修）。
WPORT=8787
DASH="http://127.0.0.1:$WPORT/"
PDIR="$ROOT/程序"
# 看板/调试浏览器如果上次换过端口（别的软件占用时这几个程序会自动换口），
# 以记录文件为准：本次“看板已在跑”检测、最后弹出的网页，全按记录走。
if [ -r "$PDIR/panel-url.txt" ]; then
  _u=$(grep -m1 -o "http://127.0.0.1:[0-9]*/" "$PDIR/panel-url.txt")
  [ -n "$_u" ] && DASH="$_u"
fi
if [ -r "$PDIR/cdp-port.txt" ]; then
  _p=$(head -1 "$PDIR/cdp-port.txt" | tr -cd "0-9")
  [ -n "$_p" ] && EPORT="$_p"
fi
root_dir="$(dirname "$0")"
# PLAT_GIVEN: 只有用户真的输了平台才算“点过”。双击不输参数只代表默认先开优课
# 首页，不冒充用户的选择（驱动开机挑页时按谁像正在刷来接，不看这个默认值）。
PLAT=""
case "$1" in chaoxing|学习通) PLAT="chaoxing"; PLAT_GIVEN=1;; esac
EDGEBIN="/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge"
LOG="$ROOT/程序/launcher.log"

echo "========== 挂机助手 · Mac 一键启动 =========="

if ! command -v python3 >/dev/null 2>&1; then
  echo "❌ 没找到 python3。请先安装 Python 3.9+"
  echo "   下载: https://www.python.org/downloads/macos/"
  read -r _; exit 1
fi

open_dash() {
  # 看板开在**刷课那个浏览器**里（整台机器只留一个浏览器窗口）。
  # 以前是 "$EDGEBIN" --new-window，走的是用户平时的 Edge 配置 ——
  # 等于又开了一个浏览器，用户原话「不然开几个浏览器」（2026-10-25）。
  # 调试口调不通（浏览器还没起来）才退回系统默认浏览器。
  python3 - "$DASH" "$EPORT" <<'PYEOF' || { open "$DASH" >/dev/null 2>&1; }
import sys
import sysplat
sys.exit(0 if sysplat.open_url(sys.argv[1], cdp_port=int(sys.argv[2])) else 1)
PYEOF
}

panel_up() {
  # 必须核对 status.json 且含本程序字段，防止顺延端口被外部软件占用时误判已在运行
  local _st
  _st=$(curl -sf --noproxy '*' --max-time 1 "${1}status.json" 2>/dev/null || true)
  printf '%s' "$_st" | grep -qE '"(running|standby)"[[:space:]]*:'
}

# ---------- 1) 看板已在跑:只补调试浏览器和看板窗口,收工 ----------
if panel_up "$DASH"; then
  echo "[1/2] 看板已在运行,不重复起"
  if curl -sf --noproxy '*' --max-time 2 "http://127.0.0.1:$EPORT/json/version" >/dev/null 2>&1; then
    echo "[2/2] 调试浏览器已就绪"
    open_dash
  else
    echo "[2/2] 调试浏览器没开,补开干净控制台..."
    python3 - "$PLAT" "$DASH" <<'PYEOF'
import sys
import launcher
plat = (sys.argv[1] or "").strip() or None
dash = (sys.argv[2] or "").strip() or None
launcher.ensure_browser(plat, start_url=dash, open_platforms=bool(plat))
PYEOF
    if [ -r "$PDIR/cdp-port.txt" ]; then
      _p2=$(head -1 "$PDIR/cdp-port.txt" | tr -cd "0-9")
      [ -n "$_p2" ] && EPORT="$_p2"
    fi
  fi
  echo ""
  echo "✅ 全部就绪。看板: $DASH"
  echo "(本窗口 3 秒后自动关闭)"
  sleep 3
  exit 0
fi

# ---------- 2) 冷启动:后台起统一入口 ----------
echo "[1/2] 启动(会自己开一个独立的调试浏览器窗口)..."
if [ "$PLAT_GIVEN" = "1" ]; then
  AUTOPLAY_OPEN_PANEL=0 AUTOPLAY_PLATFORM="$PLAT" \
    nohup python3 launcher.py --platform "$PLAT" > "$LOG" 2>&1 &
else
  # 双击不输参数：只开干净控制台，不乱弹一堆课程页
  AUTOPLAY_OPEN_PANEL=0 AUTOPLAY_PLATFORM=uooc \
    nohup python3 launcher.py > "$LOG" 2>&1 &
fi
disown

ok=0
for i in $(seq 1 40); do
  # 每轮重读一次记录：8787 被别的软件占了时看板会换端口，只认启动时那个地址
  # 会白等 40 秒然后误报"没起来"（2026-10-25 修）
  if [ -r "$PDIR/panel-url.txt" ]; then
    _u2=$(grep -m1 -o "http://127.0.0.1:[0-9]*/" "$PDIR/panel-url.txt" 2>/dev/null)
    [ -n "$_u2" ] && DASH="$_u2"
  fi
  panel_up "$DASH" && { ok=1; break; }
  sleep 1
done

echo "[2/2] 检查启动结果..."
if [ "$ok" = "1" ]; then
  # 等 launcher.py 自己的 _on_panel_ready 把调试浏览器拉起来（最多等 12 秒），
  # 避免 9222 还没通时 open_dash 误退回系统 open -a 把日常 Edge 又拉起来导致双实例冲突
  for j in $(seq 1 12); do
    if [ -r "$PDIR/cdp-port.txt" ]; then
      _p3=$(head -1 "$PDIR/cdp-port.txt" | tr -cd "0-9")
      [ -n "$_p3" ] && EPORT="$_p3"
    fi
    if curl -sf --noproxy '*' --max-time 1 "http://127.0.0.1:$EPORT/json/version" >/dev/null 2>&1; then
      break
    fi
    sleep 1
  done
  open_dash
  echo ""
  echo "✅ 全部就绪。接下来:"
  echo "   1. 在新弹出的那个专用浏览器窗口里登录你要刷的那个平台"
  echo "   2. 进到某一节课的播放页(不是课程目录页)"
  echo "   3. 看板上点「开始刷课」: $DASH"
  echo "      要换平台就点看板顶部的「优课 / 学习通」按钮,会自动切过去开着那家的页"
  echo "   关掉本终端不影响后台。日志: $LOG"
  echo ""
  echo "(本窗口 3 秒后自动关闭)"
  sleep 3
  exit 0
fi

echo "❌ 40 秒内没起来。日志最后 25 行:"
tail -25 "$LOG" 2>/dev/null
echo "(完整日志: $LOG)按回车关闭本窗口"
read -r _
exit 1

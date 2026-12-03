#!/bin/bash
# ============================================================
# 【双击运行】Mac 一键退出 · 与 Windows 一键退出.bat 同一套逻辑
#   收尾顺序：驱动（先存进度）→ 看板/启动器 → 专用调试浏览器 → 防休眠
#   - 重复双击不会报错：没在跑就说没在跑
#   - 刷课进度、成绩、用户数据全部保留，下次双击「一键刷课」接着来
#   - 关掉的只是本程序拉起的专用浏览器，不动你别的窗口
# ============================================================
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
if [ -d "$SCRIPT_DIR/程序" ]; then
  ROOT="$SCRIPT_DIR"
else
  ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
fi
cd "$ROOT/程序" || { echo "找不到「程序」文件夹: $ROOT/程序"; read -r _; exit 1; }

echo "========== 挂机助手 · Mac 一键退出 =========="
echo "正在收尾（进度会先存好）..."

if ! command -v python3 >/dev/null 2>&1; then
  echo "[失败] 没找到 python3。请先安装 Python 3.9+"
  echo "   下载: https://www.python.org/downloads/macos/"
  read -r _
  exit 1
fi

python3 exit.py
RC=$?

echo ""
if [ "$RC" = "0" ]; then
  echo "(本窗口 3 秒后自动关闭)"
  sleep 3
else
  echo "(按回车关闭本窗口，上面有没停干净的项)"
  read -r _
fi
exit "$RC"

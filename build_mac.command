#!/bin/bash
# ============================================================
# 本地一键打包 macOS 便携版 (.app + .dmg)
# 产物输出至项目根目录 dist/
# ============================================================
set -e

ROOT="$(cd "$(dirname "$0")" && pwd)"
cd "$ROOT"

VER=$(cat VERSION 2>/dev/null | tr -d '[:space:]')
VER="${VER:-1.0.0}"
ARCH=$(uname -m)
[ "$ARCH" = "x86_64" ] && ARCH_TAG="x64" || ARCH_TAG="$ARCH"

echo "========== 挂机助手 · macOS 本地一键打包 (v${VER} / ${ARCH_TAG}) =========="

if ! command -v python3 >/dev/null 2>&1; then
  echo "❌ 未找到 python3，请先安装 Python 3.9+"
  exit 1
fi

echo "[1/4] 检查/安装打包依赖 (pyinstaller / pystray / pillow)..."
python3 -c "import PyInstaller, pystray, PIL" 2>/dev/null || \
  python3 -m pip install --upgrade pyinstaller pystray pillow

echo "[2/4] 生成双端应用与菜单栏图标..."
python3 "$ROOT/程序/make_icons.py"

echo "[3/4] 构建 挂机助手.app..."
(cd "$ROOT/程序" && python3 -m PyInstaller -y uooc_mac.spec)

echo "[4/4] 封装便携版 .dmg..."
OUT_DIR="$ROOT/dist"
STAGE="$ROOT/程序/build/dmg_stage"
DMG="$OUT_DIR/autoplay-panel-v${VER}-mac-${ARCH_TAG}.dmg"

mkdir -p "$OUT_DIR"
rm -rf "$STAGE" "$OUT_DIR/挂机助手.app"
mkdir -p "$STAGE"

cp -R "$ROOT/程序/dist/挂机助手.app" "$OUT_DIR/挂机助手.app"
cp -R "$ROOT/程序/dist/挂机助手.app" "$STAGE/挂机助手.app"
ln -s /Applications "$STAGE/Applications"
if [ -f "$ROOT/scripts/mac_unlock.command" ]; then
  cp "$ROOT/scripts/mac_unlock.command" "$STAGE/首次打不开点我.command"
  chmod +x "$STAGE/首次打不开点我.command"
fi

hdiutil create -volname "挂机助手 v${VER}" -srcfolder "$STAGE" -ov -format UDZO "$DMG"
rm -rf "$STAGE"

echo ""
echo "✅ 打包完成！"
echo "   直接测试 App: $OUT_DIR/挂机助手.app"
echo "   分发用镜像:   $DMG"

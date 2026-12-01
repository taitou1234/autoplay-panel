#!/bin/bash
# 首次打开 macOS 未签名应用时的快速解锁脚本（放进 DMG 随包分发）
set -e

APP_NAME="挂机助手.app"
TARGET=""

if [ -d "/Applications/$APP_NAME" ]; then
  TARGET="/Applications/$APP_NAME"
elif [ -d "$HOME/Applications/$APP_NAME" ]; then
  TARGET="$HOME/Applications/$APP_NAME"
elif [ -d "$(dirname "$0")/$APP_NAME" ]; then
  # DMG 是只读卷，先把 App 拷到 /Applications 再解锁
  echo "正在将「$APP_NAME」安装到「应用程序」文件夹..."
  rm -rf "/Applications/$APP_NAME"
  cp -R "$(dirname "$0")/$APP_NAME" "/Applications/$APP_NAME"
  TARGET="/Applications/$APP_NAME"
fi

if [ -z "$TARGET" ]; then
  echo "未找到 $APP_NAME，请先将它拖入「应用程序」文件夹后再双击本脚本。"
  read -r -p "按回车键关闭..." _
  exit 1
fi

echo "正在解除 macOS 首次运行限制：$TARGET"
xattr -cr "$TARGET" 2>/dev/null || true
echo "✅ 完成，正在为你打开挂机助手（打开后图标会出现在屏幕顶部菜单栏）..."
open "$TARGET"
sleep 2

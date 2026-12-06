@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0\.."

set /p VER=<VERSION
if "%VER%"=="" set VER=1.0.0

echo ========== 挂机助手 · Windows 本地一键打包 (v%VER%) ==========

echo [1/4] 检查/安装打包依赖 (pyinstaller / pystray / pillow)...
python -c "import PyInstaller, pystray, PIL" 2>nul
if errorlevel 1 (
  python -m pip install --upgrade pyinstaller pystray pillow
)

echo [2/4] 生成双端应用与托盘图标...
python 程序\make_icons.py

echo [3/4] 构建 Windows 绿色目录版...
pushd 程序
python -m PyInstaller -y uooc_win.spec
popd

echo [4/4] 打包便携 zip（内含顶层「挂机助手」文件夹）...
if not exist dist mkdir dist
set "ZIP_PATH=dist\挂机助手-v%VER%-win-x64.zip"
python scripts\pack_win_zip.py --out-dir dist --version "%VER%"
if errorlevel 1 (
  echo ❌ 打包 zip 失败，请检查上方报错。
  pause
  exit /b 1
)

echo.
echo ✅ 打包完成：%ZIP_PATH%
echo    解压后直接双击「挂机助手\挂机助手.exe」即可使用。
pause

@echo off
chcp 65001 >nul
cd /d "%~dp0"
setlocal

echo === 打包 Windows 免安装 exe ===
where py >nul 2>nul && set "PY=py -3"
if not defined PY where python >nul 2>nul && set "PY=python"
if not defined PY (
  echo 需要先装 Python 3.9+（只需装一次，产物不需要）
  pause & exit /b 1
)

echo [1/3] 安装 PyInstaller...
%PY% -m pip install --upgrade pyinstaller || (pause & exit /b 1)

echo [2/3] 打包...
%PY% -m PyInstaller -y uooc_win.spec || (pause & exit /b 1)

echo [3/3] 收尾...
echo.
echo 完成: dist\挂机助手.exe
echo 把这个 exe 单独拷给别人就能跑（对方不用装 Python）
pause

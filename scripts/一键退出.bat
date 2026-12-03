@echo off
chcp 65001 >nul
setlocal enabledelayedexpansion
set "ROOT=%~dp0"
if not exist "%ROOT%程序\exit.py" if exist "%ROOT%..\程序\exit.py" (
  for %%I in ("%ROOT%..") do set "ROOT=%%~fI\"
)
cd /d "%ROOT%"
title 挂机助手 · 一键退出
echo ========== 挂机助手 · Windows 一键退出 ==========
echo 收尾顺序：驱动（先存进度）→ 看板 → 专用调试浏览器
echo 刷课进度和用户数据都保留，下次双击「一键刷课」接着来。
echo.

rem ---------- 0) 文件齐不齐 ----------
if not exist "%ROOT%程序\exit.py" (
  echo [失败] 缺少 程序\exit.py。包没解压完整，或者被杀毒软件隔离了。
  echo 请先把压缩包「全部解压」到桌面，再双击解压出来的 一键退出.bat。
  pause
  exit /b 1
)

rem ---------- 1) 找 Python：包里自带优先 ----------
set "PY="
if exist "%ROOT%python\python.exe" set "PY=%ROOT%python\python.exe"
if not defined PY (
  where py >nul 2>nul && set "PY=py -3"
)
if not defined PY (
  where python >nul 2>nul && set "PY=python"
)
if not defined PY (
  echo [失败] 找不到 Python。重新解压一次整个包，别删里面的 python 文件夹。
  pause
  exit /b 1
)

rem ---------- 2) 执行退出 ----------
cd /d "%ROOT%程序"
if exist "%ROOT%python\python.exe" (
  "%PY%" exit.py
) else (
  %PY% exit.py
)
set "RC=%ERRORLEVEL%"

echo.
if "%RC%"=="0" (
  echo (本窗口 3 秒后自动关闭)
  timeout /t 3 >nul
) else (
  echo (按任意键关闭本窗口，上面有没停干净的项)
  pause >nul
)
exit /b %RC%

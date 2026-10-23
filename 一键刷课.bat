@echo off
chcp 65001 >nul
setlocal enabledelayedexpansion
cd /d "%~dp0"
title 挂机助手

rem ============ 1) 优先用打包好的 exe，没有则用本机 Python ============
if exist "%~dp0挂机助手.exe" (
  echo [1/2] 使用打包版 exe
  "%~dp0挂机助手.exe" %*
  goto :eof
)

rem 平台可在命令行指定: 一键刷课.bat chaoxing
set PLAT=uooc
if /i "%~1"=="chaoxing" set PLAT=chaoxing
if /i "%~1"=="学习通" set PLAT=chaoxing

echo [1/2] 查找 Python...
set "PY="
where py >nul 2>nul && set "PY=py -3"
if not defined PY (
  where python >nul 2>nul && set "PY=python"
)
if not defined PY (
  echo.
  echo   没找到 Python。请先安装 Python 3.9+ 并勾选 "Add python.exe to PATH"
  echo   下载: https://www.python.org/downloads/windows/
  echo.
  pause
  exit /b 1
)

echo [2/2] 启动（平台: %PLAT%，会自己开一个独立的调试浏览器窗口）
cd /d "%~dp0程序"
%PY% launcher.py --platform %PLAT%
if errorlevel 1 (
  echo.
  echo 启动失败，看上面的报错。日志: driver.log / serve 窗口输出
  pause
)

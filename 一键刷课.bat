@echo off
chcp 65001 >nul
setlocal enabledelayedexpansion
cd /d "%~dp0"
title 挂机助手

rem ============ 1) 优先用打包好的 exe，没有则用本机 Python ============
if exist "%~dp0挂机助手.exe" (
  echo [1/2] 使用打包版 exe
  "%~dp0挂机助手.exe" %*
  rem exe 挂了必须留个窗口说一声：以前直接 goto :eof，闪退回桌面，
  rem 用户只会说「双击没反应」，连报错都看不到（2026-10-25 修）
  if errorlevel 1 (
    echo.
    echo 打包版启动失败（错误码 !errorlevel!）。请点「出问题点这个.bat」看诊断，
    echo 或者把这一屏截图反馈。下面这条命令能看到具体报错：
    echo    "%~dp0挂机助手.exe"
    pause
  )
  goto :eof
)

rem 平台可在命令行指定: 一键刷课.bat chaoxing
rem PLAT就绪后给 launcher；PLAT_GIVEN 只有真输参数才置 1——
rem 双击不输参数默认开优课首页，但不冒充用户的选择（驱动开机挑页时按谁像正在刷来接）。
set PLAT=uooc
set PLAT_GIVEN=0
if /i "%~1"=="chaoxing" set PLAT=chaoxing
if /i "%~1"=="学习通" set PLAT=chaoxing
if /i "%PLAT%"=="chaoxing" set PLAT_GIVEN=1
if /i "%PLAT_GIVEN%"=="1" set "PLATARG=--platform %PLAT%"

echo [1/2] 查找 Python...
set "PYEXE="
set "PY="
rem 2026-10-24 起：包里自带一份免安装 Python（python 文件夹），优先用它，
rem 这样新电脑上什么都不用装；没有这个文件夹时仍会找系统装的 Python。
if exist "%~dp0python\python.exe" set "PYEXE=%~dp0python\python.exe"
if not defined PYEXE (
  where py >nul 2>nul && set "PY=py -3"
)
if not defined PYEXE if not defined PY (
  where python >nul 2>nul && set "PY=python"
)
if not defined PYEXE if not defined PY (
  echo.
  echo   没找到 Python。正常情况包里自带了（python 文件夹），给它一起解压了
  echo   再双击就能用；如果整个包都没问题但还是提示这个，也可以装个 Python 3.9+
  echo   并勾选 "Add python.exe to PATH"。下载: https://www.python.org/downloads/windows/
  echo.
  pause
  exit /b 1
)

echo [2/2] 启动（平台: %PLAT%，会自己开一个独立的调试浏览器窗口）
echo 提示：这个黑色窗口要一直开着（最小化没问题），关掉它就停止刷课了
echo 如果它闪退或报错，先看上面的提示；重开一次不行就点「出问题点这个.bat」
cd /d "%~dp0程序"
if defined PYEXE (
  "%PYEXE%" launcher.py %PLATARG%
) else (
  %PY% launcher.py %PLATARG%
)
if errorlevel 1 (
  echo.
  echo 启动失败，看上面的报错。日志: driver.log / serve 窗口输出
  pause
)
echo.
echo 若上面显示“看板已在运行”，说明本来就在刷了，关掉本窗口即可。

@echo off
chcp 65001 >nul
setlocal enabledelayedexpansion
set "ROOT=%~dp0"
if not exist "%ROOT%程序\launcher.py" if exist "%ROOT%..\程序\launcher.py" (
  for %%I in ("%ROOT%..") do set "ROOT=%%~fI\"
)
cd /d "%ROOT%"
title 挂机助手
set "LOG=%ROOT%程序\启动日志.txt"
if not exist "%ROOT%程序" set "LOG=%ROOT%启动日志.txt"

rem ======================================================================
rem  每次启动先留一行。双击后窗口一闪就没的话，打开这个 txt 就知道
rem  走到哪一步挂的（2026-10-27 加：新电脑上最常见的是没解压和被杀毒删文件）
rem  日志超过 200KB 就清空重来，别陪对方电脑过一辈子
rem ======================================================================
if exist "%LOG%" for %%A in ("%LOG%") do if %%~zA GTR 200000 type nul >"%LOG%"
echo. >>"%LOG%"
echo ==== %DATE% %TIME% 启动 ==== >>"%LOG%"

rem ---------- 0) 是不是在压缩软件里直接双击的 ----------
rem WinRAR 解压到临时目录叫 Rar$DIa0.xxx，7-Zip 叫 7zOxxxx.tmp。
rem 这种情况 python.exe 根本调不起来，表现就是窗口闪一下。
echo %ROOT% | findstr /i /c:"Rar$" /c:"7zO" >nul
if not errorlevel 1 (
  set "FAILWHY=你现在是在压缩软件里直接双击的，这样一定打不开。请先把压缩包「全部解压」到桌面，再双击解压出来的 开始刷课.bat。"
  goto :fail_nodiag
)

rem ---------- 1) 有打包好的 exe 就优先用 ----------
set "APPEXE="
if exist "%ROOT%程序\挂机助手.exe" set "APPEXE=%ROOT%程序\挂机助手.exe"
if not defined APPEXE if exist "%ROOT%挂机助手.exe" set "APPEXE=%ROOT%挂机助手.exe"
if defined APPEXE (
  echo [1/2] 使用打包版 exe: !APPEXE! >>"%LOG%"
  start "" "!APPEXE!" %*
  if errorlevel 1 (
    set "FAILWHY=打包版 exe 启动失败（错误码 !errorlevel!）。"
    goto :fail
  )
  goto :eof
)

rem ---------- 2) 文件齐不齐 ----------
if not exist "%ROOT%程序\launcher.py" (
  set "FAILWHY=缺少 程序\launcher.py。包没解压完整，或者被杀毒软件隔离了。"
  goto :fail
)
if not exist "%ROOT%程序\index.html" (
  set "FAILWHY=缺少 程序\index.html。包没解压完整，或者被杀毒软件隔离了。"
  goto :fail
)

rem ---------- 3) 平台参数 ----------
set PLAT=uooc
set PLAT_GIVEN=0
if /i "%~1"=="chaoxing" set PLAT=chaoxing
if /i "%~1"=="学习通" set PLAT=chaoxing
if /i "%PLAT%"=="chaoxing" set PLAT_GIVEN=1
if /i "%PLAT_GIVEN%"=="1" set "PLATARG=--platform %PLAT%"

rem ---------- 4) 找 Python：包里自带优先 ----------
echo [1/2] 查找 Python... 
set "PYEXE="
set "PY="
if exist "%ROOT%程序\python\python.exe" set "PYEXE=%ROOT%程序\python\python.exe"
if not defined PYEXE if exist "%ROOT%python\python.exe" set "PYEXE=%ROOT%python\python.exe"
if not defined PYEXE (
  where py >nul 2>nul && set "PY=py -3"
)
if not defined PYEXE if not defined PY (
  where python >nul 2>nul && set "PY=python"
)
if not defined PYEXE if not defined PY (
  set "FAILWHY=找不到 Python。包里的 python 文件夹可能在解压时丢了，重新解压一次整个包。"
  goto :fail
)
echo [2/2] 用的解释器: %PYEXE%%PY% >>"%LOG%"

echo [2/2] 启动（平台: %PLAT%，会自动开一个独立的调试浏览器窗口）
echo 提示：这个黑色窗口要一直开着（最小化没问题），关掉它就停止刷课了
echo 如果它闪退或报错，先看上面的提示；重开一次不行就点「出问题点这个.bat」
cd /d "%ROOT%程序"
if defined PYEXE (
  "%PYEXE%" launcher.py %PLATARG%
) else (
  %PY% launcher.py %PLATARG%
)
if errorlevel 1 (
  set "FAILWHY=python 启动 launcher.py 时报错（错误码 !errorlevel!）。"
  goto :fail
)
echo.
echo 若上面显示“看板已在运行”，说明本来就在刷了，关掉本窗口即可。
echo [完成] 正常退出 >>"%LOG%"
goto :eof

rem ======================================================================
rem  失败出口：先把原因说清楚，再自动生成诊断文件
rem ======================================================================
:fail
echo. >>"%LOG%"
echo [失败] !FAILWHY! >>"%LOG%"

:fail_nodiag
echo.
echo   ------------------------------------------------------------
echo   !FAILWHY!
echo   ------------------------------------------------------------
echo.
echo   接下来会自动生成一个诊断文件，把这个 txt 发给我就能定位问题。
echo   按任意键继续...
pause >nul

echo. >>"%LOG%"
echo [诊断] 已生成 程序\诊断_日期_时间.txt >>"%LOG%"
if exist "%ROOT%程序\出问题点这个.bat" (
  call "%ROOT%程序\出问题点这个.bat"
) else if exist "%ROOT%出问题点这个.bat" (
  call "%ROOT%出问题点这个.bat"
)
echo.
echo   诊断文件在「程序」文件夹里，名字是 诊断_日期_时间.txt。
echo   上面这一屏也可以直接截图。
pause
exit /b 1

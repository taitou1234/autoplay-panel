@echo off
chcp 65001 >nul
setlocal disabledelayedexpansion
set "ROOT=%~dp0"
if not exist "%ROOT%程序\launcher.py" if exist "%ROOT%..\程序\launcher.py" (
  for %%I in ("%ROOT%..") do set "ROOT=%%~fI\"
)
title 挂机助手
set "PROG=%ROOT%程序"
set "LAUNCHER=%PROG%\launcher.py"
set "LOG=%PROG%\启动日志.txt"
if not exist "%PROG%" set "LOG=%ROOT%启动日志.txt"

rem 若程序目录不可写（例如微信只读目录），把启动日志回退到系统临时目录
(>>"%LOG%" echo.) 2>nul
if errorlevel 1 (
  set "LOG=%TEMP%\挂机助手-启动日志.txt"
  (>>"%LOG%" echo.) 2>nul
)

rem ======================================================================
rem  每次启动先留一行。双击后窗口一闪就没的话，打开这个 txt 就知道
rem  走到哪一步挂的；Python 报错原文也会自动写入，不等用户按任意键。
rem  日志超过 200KB 就清空重来，别陪对方电脑过一辈子。
rem ======================================================================
if exist "%LOG%" for %%A in ("%LOG%") do if %%~zA GTR 200000 type nul >"%LOG%"
>>"%LOG%" echo.
>>"%LOG%" echo ==== %DATE% %TIME% 启动 ====
>>"%LOG%" echo [0/2] 启动目录: "%ROOT%"

rem ---------- 0) 是不是在压缩软件里直接双击的 ----------
rem WinRAR 解压到临时目录叫 Rar$DIa0.xxx，7-Zip 叫 7zOxxxx.tmp。
rem 这种情况 python.exe 根本调不起来，表现就是窗口闪一下。
echo "%ROOT%" | findstr /i /c:"Rar$" /c:"7zO" >nul
if not errorlevel 1 (
  set "FAILWHY=你现在是在压缩软件里直接双击的，这样一定打不开。请先把压缩包「全部解压」到桌面，再双击解压出来的 开始刷课.bat。"
  goto :fail_nodiag
)

rem ---------- 0.5) 检查是否在微信接收文件夹内运行 ----------
set "IN_WECHAT=0"
echo "%ROOT%" | findstr /i /c:"xwechat_files" /c:"WeChat Files" >nul
if not errorlevel 1 (
  set "IN_WECHAT=1"
  >>"%LOG%" echo [提示] 检测到当前位于微信接收目录，可能受只读权限、路径过长或杀毒拦截影响。
  echo [提示] 检测到当前文件夹还在微信接收目录里，如遇异常建议整个文件夹剪切到桌面再运行。
)

rem ---------- 1) 有打包好的 exe 就优先用 ----------
set "APPEXE="
if exist "%PROG%\挂机助手.exe" set "APPEXE=%PROG%\挂机助手.exe"
if not defined APPEXE if exist "%ROOT%挂机助手.exe" set "APPEXE=%ROOT%挂机助手.exe"
if defined APPEXE goto :run_exe

rem ---------- 2) 文件齐不齐 ----------
if not exist "%LAUNCHER%" (
  set "FAILWHY=缺少 程序\launcher.py。包没解压完整，或者被杀毒软件隔离了。"
  goto :fail
)
if not exist "%PROG%\index.html" (
  set "FAILWHY=缺少 程序\index.html。包没解压完整，或者被杀毒软件隔离了。"
  goto :fail
)

rem ---------- 3) 平台参数 ----------
set "PLAT=uooc"
set "PLAT_GIVEN=0"
set "PLATARG="
if /i "%~1"=="chaoxing" set "PLAT=chaoxing"
if /i "%~1"=="学习通" set "PLAT=chaoxing"
if /i "%PLAT%"=="chaoxing" set "PLAT_GIVEN=1"
if "%PLAT_GIVEN%"=="1" set "PLATARG=--platform %PLAT%"

rem ---------- 4) 找 Python：包里自带优先 ----------
echo [1/2] 查找 Python...
set "PYEXE="
set "PY="
if exist "%PROG%\python\python.exe" set "PYEXE=%PROG%\python\python.exe"
if not defined PYEXE if exist "%ROOT%python\python.exe" set "PYEXE=%ROOT%python\python.exe"
if not defined PYEXE (
  where py >nul 2>nul && set "PY=py -3"
)
if not defined PYEXE if not defined PY (
  where python >nul 2>nul && set "PY=python"
)
if not defined PYEXE if not defined PY (
  set "FAILWHY=找不到 Python。包里的 python 文件夹可能在解压时丢了，或被杀毒软件删了，重新解压一次整个包。"
  goto :fail
)
>>"%LOG%" echo [2/2] 用的解释器: "%PYEXE%%PY%"

echo [2/2] 启动（平台: %PLAT%，会自动开一个独立的调试浏览器窗口）
echo 提示：这个黑色窗口要一直开着（最小化没问题），关掉它就停止刷课了
echo 如果它闪退或报错，先看上面的提示；重开一次不行就点「程序\出问题点这个.bat」

rem 切换工作目录并校验是否成功，同时用绝对路径调用 launcher.py，根治找不到脚本（错误码 2）
pushd "%PROG%" 2>nul
if errorlevel 1 (
  set "FAILWHY=无法进入「程序」文件夹（可能是路径过长、含特殊字符或权限受限）。请把整个文件夹剪切到桌面再重试。"
  goto :fail
)

set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"
set "ERRTMP=%TEMP%\guaji_stderr_%RANDOM%_%RANDOM%.txt"
if exist "%ERRTMP%" del /q "%ERRTMP%" >nul 2>nul

if defined PYEXE (
  "%PYEXE%" "%LAUNCHER%" %PLATARG% 2>"%ERRTMP%"
) else (
  %PY% "%LAUNCHER%" %PLATARG% 2>"%ERRTMP%"
)
set "PYRC=%errorlevel%"
popd >nul 2>nul

if not "%PYRC%"=="0" (
  set "FAILWHY=python 启动 launcher.py 时报错（错误码 %PYRC%）。"
  goto :fail_with_stderr
)
if exist "%ERRTMP%" del /q "%ERRTMP%" >nul 2>nul
echo.
echo 若上面显示“看板已在运行”，说明本来就在刷了，关掉本窗口即可。
>>"%LOG%" echo [完成] 正常退出
goto :eof

:run_exe
>>"%LOG%" echo [1/2] 使用打包版 exe: "%APPEXE%"
start "" "%APPEXE%" %*
set "EXERC=%errorlevel%"
if not "%EXERC%"=="0" (
  set "FAILWHY=打包版 exe 启动失败（错误码 %EXERC%）。"
  goto :fail
)
goto :eof

rem ======================================================================
rem  失败出口：先把原因与 Python 报错原文落盘，再提示生成诊断文件
rem ======================================================================
:fail_with_stderr
>>"%LOG%" echo.
>>"%LOG%" echo [失败] %FAILWHY%
if "%IN_WECHAT%"=="1" (
  >>"%LOG%" echo [建议] 当前路径位于微信接收文件夹，请把整个「挂机助手」文件夹剪切到桌面再双击启动。
)
if exist "%ERRTMP%" goto :dump_stderr
goto :fail_show

:dump_stderr
set "ERRSIZE=0"
for %%E in ("%ERRTMP%") do set "ERRSIZE=%%~zE"
if not "%ERRSIZE%"=="" if %ERRSIZE% GTR 0 (
  >>"%LOG%" echo ----- Python 报错详情 -----
  >>"%LOG%" type "%ERRTMP%"
  >>"%LOG%" echo ---------------------------
  echo.
  echo ----- Python 报错详情 -----
  type "%ERRTMP%"
  echo ---------------------------
)
del /q "%ERRTMP%" >nul 2>nul
goto :fail_show

:fail
>>"%LOG%" echo.
>>"%LOG%" echo [失败] %FAILWHY%
if "%IN_WECHAT%"=="1" (
  >>"%LOG%" echo [建议] 当前路径位于微信接收文件夹，请把整个「挂机助手」文件夹剪切到桌面再双击启动。
)

:fail_show
echo.
echo   ------------------------------------------------------------
echo   %FAILWHY%
if "%IN_WECHAT%"=="1" echo   建议：先把整个「挂机助手」文件夹剪切到桌面，再双击启动。
echo   ------------------------------------------------------------
echo.
echo   完整报错已写入：%LOG%
echo   接下来会自动生成一个诊断文件，把这个 txt 发给我就能定位问题。
echo   按任意键继续...
pause >nul

>>"%LOG%" echo.
>>"%LOG%" echo [诊断] 开始运行诊断脚本
if exist "%PROG%\出问题点这个.bat" (
  call "%PROG%\出问题点这个.bat"
) else if exist "%ROOT%出问题点这个.bat" (
  call "%ROOT%出问题点这个.bat"
)
echo.
echo   诊断文件在「程序」文件夹里，名字是 诊断_日期_时间.txt。
echo   上面这一屏也可以直接截图。
pause
exit /b 1

:fail_nodiag
>>"%LOG%" echo.
>>"%LOG%" echo [失败] %FAILWHY%
echo.
echo   ------------------------------------------------------------
echo   %FAILWHY%
echo   ------------------------------------------------------------
echo.
pause
exit /b 1

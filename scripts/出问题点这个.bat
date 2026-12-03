@echo off
chcp 65001 >nul
setlocal
set "ROOT=%~dp0"
if not exist "%ROOT%程序\doctor.py" if exist "%ROOT%..\程序\doctor.py" (
  for %%I in ("%ROOT%..") do set "ROOT=%%~fI\"
)
cd /d "%ROOT%程序"
set "OUT=诊断_%DATE:~0,4%%DATE:~5,2%%DATE:~8,2%_%TIME:~0,2%%TIME:~3,2%.txt"
set "OUT=%OUT: =0%"

rem 优先用包里自带的免安装 Python（python 文件夹），没有才找系统装的
set "PYEXE="
set "PY="
if exist "%ROOT%python\python.exe" set "PYEXE=%ROOT%python\python.exe"
if not defined PYEXE (where py >nul 2>nul && set "PY=py -3")
if not defined PYEXE if not defined PY (where python >nul 2>nul && set "PY=python")

rem powershell 在企业电脑上可能被策略禁掉；禁掉就直接贴整份日志，别又闪一下
set "NOPS="
where powershell >nul 2>nul
if errorlevel 1 set "NOPS=1"

echo 正在收集诊断信息，几秒钟就好...
(
  echo ===== 时间 =====
  echo %DATE% %TIME%
  echo.
  echo ===== 系统 =====
  ver
  echo.
  echo ===== 包里的文件在不在 =====
  if exist "%ROOT%程序\launcher.py" (echo   程序\launcher.py   在) else (echo   程序\launcher.py   缺： 包没解压完整，或被杀毒删了)
  if exist "%ROOT%程序\index.html" (echo   程序\index.html    在) else (echo   程序\index.html    缺： 同上)
  if exist "%ROOT%python\python.exe" (echo   python\python.exe  在) else (echo   python\python.exe  缺： 杀毒软件常删这个)
  echo.
  echo ===== 启动日志（最近一次双击走到哪一步）=====
  if exist "..\启动日志.txt" (type "..\启动日志.txt") else (echo 没有 启动日志.txt，可能是在压缩软件里直接双击的)
  echo.
  echo ===== Python =====
  if defined PYEXE ("%PYEXE%" -V 2>&1)
  if defined PY (
    %PY% -V 2>&1
  )
  if not defined PYEXE if not defined PY (echo 一个 Python 都没找到)
  echo.
  echo ===== 自检 doctor.py =====
  if defined PYEXE ("%PYEXE%" doctor.py 2>&1)
  if defined PY (
    %PY% doctor.py 2>&1
  )
  if not defined PYEXE if not defined PY (echo 没有 Python，跳过自检)
  echo.
  echo ===== status.json =====
  type status.json 2>nul
  echo.
  echo ===== driver.log 最后 80 行 =====
  if defined NOPS (
    echo 这台机器没有 powershell，下面是整份 driver.log
    type driver.log 2>nul
  ) else (
    powershell -NoProfile -Command "if(Test-Path driver.log){Get-Content driver.log -Tail 80}else{'no driver.log'}"
  )
  echo.
  echo ===== serve.log 最后 30 行 =====
  if defined NOPS (
    type serve.log 2>nul
  ) else (
    powershell -NoProfile -Command "if(Test-Path serve.log){Get-Content serve.log -Tail 30}else{'no serve.log'}"
  )
) > "%OUT%" 2>&1

echo.
echo   诊断文件已生成：程序\%OUT%
echo   把这个 txt 拖进微信发给我就行（或者直接截图这一屏）。
pause

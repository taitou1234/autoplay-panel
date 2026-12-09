@echo off
chcp 65001 >nul
setlocal disabledelayedexpansion
set "ROOT=%~dp0"
if not exist "%ROOT%程序\doctor.py" if exist "%ROOT%..\程序\doctor.py" (
  for %%I in ("%ROOT%..") do set "ROOT=%%~fI\"
)
set "PROG=%ROOT%程序"
set "DOCTOR=%PROG%\doctor.py"
set "OUTNAME=诊断_%DATE:~0,4%%DATE:~5,2%%DATE:~8,2%_%TIME:~0,2%%TIME:~3,2%.txt"
set "OUTNAME=%OUTNAME: =0%"
set "OUTNAME=%OUTNAME:/=-%"
set "OUTNAME=%OUTNAME::=-%"
set "OUT=%PROG%\%OUTNAME%"

rem 若「程序」目录不可写，诊断文件自动回退到桌面或临时目录
(>>"%OUT%" echo.) 2>nul
if errorlevel 1 (
  if exist "%USERPROFILE%\Desktop" (
    set "OUT=%USERPROFILE%\Desktop\%OUTNAME%"
  ) else (
    set "OUT=%TEMP%\%OUTNAME%"
  )
) else (
  del /q "%OUT%" >nul 2>nul
)

rem 优先用包里自带的免安装 Python（兼容新版 程序\python 与旧版 python），没有才找系统装的
set "PYEXE="
set "PY="
if exist "%PROG%\python\python.exe" set "PYEXE=%PROG%\python\python.exe"
if not defined PYEXE if exist "%ROOT%python\python.exe" set "PYEXE=%ROOT%python\python.exe"
if not defined PYEXE (where py >nul 2>nul && set "PY=py -3")
if not defined PYEXE if not defined PY (where python >nul 2>nul && set "PY=python")

rem powershell 在企业电脑上可能被策略禁掉；禁掉就直接贴整份日志，别又闪一下
set "NOPS="
where powershell >nul 2>nul
if errorlevel 1 set "NOPS=1"

set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"

echo 正在收集诊断信息，几秒钟就好...
pushd "%PROG%" 2>nul
(
  echo ===== 时间 =====
  echo %DATE% %TIME%
  echo.
  echo ===== 启动目录 =====
  echo "%ROOT%"
  echo.
  echo ===== 系统 =====
  ver
  echo.
  echo ===== 包里的文件在不在 =====
  if exist "%PROG%\launcher.py" (echo   程序\launcher.py        在) else (echo   程序\launcher.py        缺： 包没解压完整，或被杀毒删了)
  if exist "%PROG%\index.html" (echo   程序\index.html         在) else (echo   程序\index.html         缺： 同上)
  if exist "%PROG%\python\python.exe" (
    echo   程序\python\python.exe  在
  ) else if exist "%ROOT%python\python.exe" (
    echo   python\python.exe       在（旧版目录位置）
  ) else (
    echo   自带 python.exe         缺： 杀毒软件常删这个，或仅使用系统 Python
  )
  echo.
  echo ===== 启动日志（最近一次双击走到哪一步）=====
  if exist "%PROG%\启动日志.txt" (
    type "%PROG%\启动日志.txt"
  ) else if exist "%ROOT%启动日志.txt" (
    type "%ROOT%启动日志.txt"
  ) else if exist "%TEMP%\挂机助手-启动日志.txt" (
    echo [来自临时目录] "%TEMP%\挂机助手-启动日志.txt"
    type "%TEMP%\挂机助手-启动日志.txt"
  ) else (
    echo 没有找到 启动日志.txt，可能是在压缩软件里直接双击的
  )
  echo.
  echo ===== Python =====
  if defined PYEXE ("%PYEXE%" -V 2>&1)
  if defined PY (%PY% -V 2>&1)
  if not defined PYEXE if not defined PY (echo 一个 Python 都没找到)
  echo.
  echo ===== 自检 doctor.py =====
  if defined PYEXE ("%PYEXE%" "%DOCTOR%" 2>&1)
  if defined PY (%PY% "%DOCTOR%" 2>&1)
  if not defined PYEXE if not defined PY (echo 没有 Python，跳过自检)
  echo.
  echo ===== status.json =====
  if exist "status.json" type "status.json" 2>nul
  echo.
  echo ===== driver.log 最后 80 行 =====
  if defined NOPS (
    echo 这台机器没有 powershell，下面是整份 driver.log
    if exist "driver.log" type "driver.log" 2>nul
  ) else (
    powershell -NoProfile -Command "if(Test-Path 'driver.log'){Get-Content 'driver.log' -Tail 80}else{'no driver.log'}"
  )
  echo.
  echo ===== serve.log 最后 30 行 =====
  if defined NOPS (
    if exist "serve.log" type "serve.log" 2>nul
  ) else (
    powershell -NoProfile -Command "if(Test-Path 'serve.log'){Get-Content 'serve.log' -Tail 30}else{'no serve.log'}"
  )
) > "%OUT%" 2>&1
popd >nul 2>nul

echo.
echo   诊断文件已生成：%OUT%
echo   把这个 txt 拖进微信发给我就行（或者直接截图这一屏）。
pause

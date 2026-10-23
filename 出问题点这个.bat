@echo off
chcp 65001 >nul
cd /d "%~dp0程序"
setlocal
set "OUT=诊断_%DATE:~0,4%%DATE:~5,2%%DATE:~8,2%_%TIME:~0,2%%TIME:~3,2%.txt"
set "OUT=%OUT: =0%"

echo 收集诊断信息 -> %OUT%
(
  echo ===== 时间 =====
  echo %DATE% %TIME%
  echo.
  echo ===== 系统 =====
  ver
  echo.
  echo ===== Python =====
  py -3 -V 2>&1
  python -V 2>&1
  echo.
  echo ===== 自检 =====
  py -3 doctor.py 2>&1
  python doctor.py 2>&1
  echo.
  echo ===== status.json =====
  type status.json 2>nul
  echo.
  echo ===== driver.log 最后 80 行 =====
  powershell -NoProfile -Command "if(Test-Path driver.log){Get-Content driver.log -Tail 80}else{'no driver.log'}"
  echo.
  echo ===== serve.log 最后 30 行 =====
  powershell -NoProfile -Command "if(Test-Path serve.log){Get-Content serve.log -Tail 30}else{'no serve.log'}"
) > "%OUT%" 2>&1

echo.
echo 完成: %OUT%
echo 把这个 txt 发给我就行。
pause

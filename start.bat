@echo off
chcp 65001 >nul
rem ASCII 文件名的启动入口（防止中文文件名在某些解压工具里变乱码）
call "%~dp0一键刷课.bat" %*

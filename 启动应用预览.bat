@echo off
chcp 65001 >nul
title ProCode 生成应用预览
set "PY=D:\Anaconda\python.exe"
if not exist "%PY%" set "PY=python"
cd /d "%~dp0"

rem 由 preview_launcher.py 完成：复用同工程实例 / 自动选空闲端口 / 校验 /api/meta 身份
rem / 写 preview_endpoint.json / 确认可访问后再打开浏览器。保持本窗口开启即可。
"%PY%" -u "%~dp0workflow\backend\preview_launcher.py"
echo.
echo 应用预览已结束；若窗口一闪而过，请查看上方报错。
pause

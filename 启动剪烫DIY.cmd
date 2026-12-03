@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"
set "DIY_PYTHON=python"
if exist "%~dp0.venv\Scripts\python.exe" set "DIY_PYTHON=%~dp0.venv\Scripts\python.exe"
"%DIY_PYTHON%" -X utf8 -m hair_ops serve --root . --port 8770 --open
if errorlevel 1 (
  echo.
  echo 启动失败：请检查所用 Python 已安装 requirements-operations.txt 中的依赖。
  echo 如果 8770 端口正在使用，请先在旧服务窗口按 Ctrl+C，再重新启动。
  pause
)
endlocal

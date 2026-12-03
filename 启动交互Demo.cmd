@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"
where python >nul 2>nul
if errorlevel 1 (
  echo 未找到 Python。请在已安装 NumPy、SciPy 的 Anaconda Prompt 中运行本文件。
  pause
  exit /b 1
)
python scripts\haircut_demo_launch.py
if errorlevel 1 pause
endlocal

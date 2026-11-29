@echo off
chcp 65001 >nul
python "%~dp0devsuite.py"
if errorlevel 1 (
  echo.
  echo 操作没有完成，请把窗口里的提示发给小康。
)
pause

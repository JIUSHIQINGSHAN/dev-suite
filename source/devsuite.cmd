@echo off
setlocal
python "%~dp0devsuite.py" %*
exit /b %errorlevel%

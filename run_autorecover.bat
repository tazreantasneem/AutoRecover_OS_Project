@echo off
cd /d "%~dp0"
py -3 main.py
if errorlevel 1 (
  echo.
  echo AutoRecover could not start. Check that Python 3 and requirements are installed.
  pause
)

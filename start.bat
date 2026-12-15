@echo off
cd /d "%~dp0"
if exist ".venv\Scripts\python.exe" (
  ".venv\Scripts\python.exe" dock.py
) else (
  python dock.py
)
if errorlevel 1 pause

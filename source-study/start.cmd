@echo off
cd /d "%~dp0.."
set PYTHONUTF8=1
".venv\Scripts\python.exe" ".agents\skills\project-source-tutor\scripts\tutor.py" serve "source-study\globex" --open
if errorlevel 1 pause

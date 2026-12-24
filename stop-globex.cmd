@echo off
setlocal
cd /d "%~dp0"
docker --context desktop-linux compose -p globex -f docker/compose.teaching.yaml stop
if errorlevel 1 (
    if /i not "%~1"=="--no-pause" pause
    exit /b 1
)

@echo off
setlocal
cd /d "%~dp0"
set "COMPOSE=docker --context desktop-linux compose -p globex -f docker/compose.teaching.yaml"
docker --context desktop-linux info >nul 2>&1
if errorlevel 1 (
    echo Starting Docker Desktop...
    docker desktop start --timeout 180
    if errorlevel 1 goto fail
)
echo Starting Globex...
%COMPOSE% up -d --wait --wait-timeout 300
if errorlevel 1 goto fail
curl.exe --noproxy "*" -fsS --max-time 10 http://127.0.0.1:5283/health >nul
if errorlevel 1 goto fail
echo Globex ready at http://127.0.0.1:5283/
if /i not "%~1"=="--no-browser" start "" "http://127.0.0.1:5283/"
exit /b 0
:fail
echo Failed. Check Docker Desktop, runtime\teaching and ports 8200 / 5283.
%COMPOSE% logs --tail 12
if /i not "%~1"=="--no-browser" pause
exit /b 1

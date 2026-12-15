@echo off
setlocal
cd /d "%~dp0"
title KardsJJ - Offline checks
python -X utf8 -B -m client.tasks %*
set "result=%ERRORLEVEL%"
if "%~1"=="" pause
exit /b %result%

@echo off
setlocal
cd /d "%~dp0"
title KardsJJ - Kards-Tools Console
"data\kardstool-local\console-v2\.venv\Scripts\python.exe" -X utf8 -B -m client.control.host --admin %*
if errorlevel 1 pause

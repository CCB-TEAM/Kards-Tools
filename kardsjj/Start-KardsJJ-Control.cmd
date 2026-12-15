@echo off
setlocal
cd /d "%~dp0"
title KardsTool - Battle Control
"data\kardstool-local\console-v2\.venv\Scripts\python.exe" -X utf8 -B -m client.control.host %*
if errorlevel 1 pause

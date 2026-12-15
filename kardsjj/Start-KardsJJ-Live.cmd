@echo off
setlocal
cd /d "%~dp0"
title KardsTool - Spectator
python -X utf8 -B -m client --watch %*
if errorlevel 1 pause

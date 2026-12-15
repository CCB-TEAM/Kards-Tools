@echo off
setlocal
cd /d "%~dp0"
title KardsTool - Local Tracker
python -X utf8 -B -m client %*
if errorlevel 1 pause

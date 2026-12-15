@echo off
setlocal
cd /d "%~dp0"
title KardsTool - Local Record
python -X utf8 -B -m client --pick
if errorlevel 1 pause

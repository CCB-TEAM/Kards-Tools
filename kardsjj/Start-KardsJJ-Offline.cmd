@echo off
setlocal
set "PYLAUNCHER_ALLOW_INSTALL="
set "PYLAUNCHER_ALWAYS_INSTALL="
cd /d "%~dp0scripts" || exit /b 1
py.exe -3.12 -E -s -B -X utf8 -c "import tkinter, kards_rules.panel" >nul 2>&1
if not errorlevel 1 (
    where.exe pyw.exe >nul 2>&1
    if not errorlevel 1 (
        start "" pyw.exe -3.12 -E -s -B -X utf8 -m kards_rules.panel
        exit /b
    )
)
python.exe -E -s -B -X utf8 -c "import sys, tkinter, kards_rules.panel; assert sys.version_info >= (3, 12)"
if not errorlevel 1 (
    where.exe pythonw.exe >nul 2>&1
    if not errorlevel 1 (
        start "" pythonw.exe -E -s -B -X utf8 -m kards_rules.panel
        exit /b
    )
)
echo KardsJJ requires a local Python 3.12 installation with Tkinter.
pause
exit /b 1

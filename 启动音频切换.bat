@echo off
cd /d "%~dp0"

set "PYTHON=C:\Users\Administrator\AppData\Local\Programs\Python\Python313\pythonw.exe"
set "PIPPY=C:\Users\Administrator\AppData\Local\Programs\Python\Python313\python.exe"

echo ============================================
echo     Audio Device Auto-Switcher
echo ============================================
echo.

rem Check admin privileges
NET SESSION >nul 2>&1
if %errorlevel% neq 0 (
    echo [Info] Admin rights needed, re-launching...
    powershell -Command "Start-Process '%~f0' -Verb RunAs -WorkingDirectory '%~dp0'"
    exit
)
echo        Admin rights confirmed
echo.

rem Install dependencies
echo [1/2] Checking dependencies...
%PIPPY% -m pip install psutil pycaw -q
if %errorlevel% neq 0 (
    echo [FAIL] Please install manually:
    echo        %PIPPY% -m pip install psutil pycaw
    pause
    exit /b 1
)
echo        Done
echo.

rem Launch GUI
echo [2/2] Launching GUI...
start "" %PYTHON% "%~dp0audio_switcher_gui.py"
echo.
echo Success! Check system tray for the icon.
echo.
timeout /t 3 /nobreak >nul
exit

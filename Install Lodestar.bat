@echo off
setlocal
cd /d "%~dp0"
title Install Lodestar
echo.
echo   Installing Lodestar
echo   -------------------
echo.

rem Find Python 3.11 or newer. The Microsoft Store stub fails the first test, so it is skipped.
set "PY="
py -3 -c "import sys" >nul 2>nul && set "PY=py -3"
if defined PY goto :checkversion
python -c "import sys" >nul 2>nul && set "PY=python"
:checkversion
if not defined PY goto :nopython
%PY% -c "import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)" >nul 2>nul
if errorlevel 1 goto :nopython

if exist ".venv\Scripts\pythonw.exe" goto :havevenv
echo Setting up a private Python folder for Lodestar...
%PY% -m venv .venv
if errorlevel 1 goto :failed
:havevenv

echo Installing what Lodestar needs. The first time this takes a minute or two...
".venv\Scripts\python.exe" -m pip install --disable-pip-version-check --quiet -r requirements.txt
if errorlevel 1 goto :failed

echo Adding the optional custom window (Lodestar's own title bar). This is allowed to fail...
".venv\Scripts\python.exe" -m pip install --disable-pip-version-check --quiet -r requirements-shell.txt >nul 2>nul
if errorlevel 1 echo   The custom window could not be added, so Lodestar will use the standard window. Nothing else is affected.

echo Putting a Lodestar icon on your desktop and in the Start menu...
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0tools\make_shortcut.ps1" -Root "%~dp0."
if errorlevel 1 goto :failed

echo.
echo   Done. Open Lodestar from the icon on your desktop or from the Start menu.
echo   Closing its window stops it, so there is nothing to shut down.
echo.
choice /c YN /n /m "Open Lodestar now? (Y/N) "
if errorlevel 2 goto :end
start "" ".venv\Scripts\pythonw.exe" "lodestar.pyw"
:end
endlocal
exit /b 0

:nopython
echo   Lodestar needs Python 3.11 or newer, and it was not found.
echo.
echo   1. Download Python from https://www.python.org/downloads/
echo   2. In the Python installer, tick "Add python.exe to PATH" before you click Install.
echo   3. Run this file again.
echo.
pause
exit /b 1

:failed
echo.
echo   Something went wrong. The lines above say what. If you are stuck, copy them and send them over.
echo.
pause
exit /b 1

@echo off
setlocal
title Amanat
cd /d "%~dp0"
echo.
echo  Amanat setup and start. The first run downloads packages and can take several minutes.
echo.

if exist ".venv\Scripts\python.exe" goto packages

echo [1/3] Finding Python 3.12...
py -3.12 --version >nul 2>&1
if not errorlevel 1 goto makevenv
echo       Not found. Installing it next to your current Python...
py install 3.12
py -3.12 --version >nul 2>&1
if errorlevel 1 (
  echo.
  echo  Python 3.12 could not be installed.
  goto failed
)

:makevenv
py -3.12 -m venv .venv
if errorlevel 1 (
  echo.
  echo  The virtual environment could not be created.
  goto failed
)

:packages
".venv\Scripts\python.exe" -c "import amanat, rbcl, sklearn, pandas, fastapi, uvicorn" >nul 2>&1
if not errorlevel 1 goto run
echo [2/3] Installing packages...
".venv\Scripts\python.exe" -m pip install --log setup-log.txt -e ".[dev]"
if errorlevel 1 (
  echo.
  echo  Installing the packages failed. Details are in setup-log.txt.
  goto failed
)

:run
echo [3/3] Starting. Your browser opens when the dashboard is ready.
echo       Keep this window open. Press Ctrl+C to stop.
start "" /min powershell -NoProfile -Command "for($i=0;$i -lt 180;$i++){try{Invoke-WebRequest -UseBasicParsing http://127.0.0.1:8000/ | Out-Null;Start-Process http://127.0.0.1:8000/;break}catch{Start-Sleep 1}}"
".venv\Scripts\python.exe" -m amanat.cli demo
if errorlevel 1 goto failed
exit /b 0

:failed
echo.
echo  Setup stopped. The message above says what went wrong.
pause
exit /b 1

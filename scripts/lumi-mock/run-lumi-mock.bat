@echo off
setlocal
title LUMI MOCK (no API key) - http://127.0.0.1:8795/
rem Scripted LUMI mock for screen recording. No API key, no model, no database, no extra packages.
rem Usage: run-lumi-mock.bat [tape name] [speed]   (default tape: date, speed 1; 0.5 = faster)

set "HERE=%~dp0"
set "TAPE=%~1"
if "%TAPE%"=="" set "TAPE=date"
set "SPEED=%~2"
if "%SPEED%"=="" set "SPEED=1"
set "PORT=8795"
set "PYTHONUTF8=1"

set "PY="
set "PYARG="
where py >nul 2>nul
if not errorlevel 1 set "PY=py" & set "PYARG=-3" & goto :run
where python >nul 2>nul
if not errorlevel 1 set "PY=python" & goto :run
echo [ERROR] Python 3 was not found. Install it from python.org (check "Add python.exe to PATH") and run this again.
goto :end

:run
echo.
echo  LUMI mock : http://127.0.0.1:%PORT%/    (tape: %TAPE%, speed x%SPEED%)
echo  This window shows what to do next at each step. Press F5 in the browser to restart the scenario.
echo.
start "" /min cmd /c "timeout /t 2 /nobreak >nul & start http://127.0.0.1:%PORT%/"
%PY% %PYARG% "%HERE%mock_server.py" "%TAPE%" --port %PORT% --speed %SPEED%

:end
echo.
echo Mock server stopped (or failed to start). Read the message above.
pause

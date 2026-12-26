@echo off
setlocal
title China Search
cd /d "%~dp0"
set "china_search_python=%~dp0.venv\Scripts\python.exe"
if exist "%china_search_python%" goto run
echo First start: creating the project environment. This takes about a minute.
py -3 -m venv .venv 2>nul || python -m venv .venv
if not exist "%china_search_python%" (
  echo Python 3.11 or newer was not found. Install it from https://www.python.org/downloads/ and run this file again.
  pause
  exit /b 1
)
"%china_search_python%" -m pip install --quiet -e ".[mcp]"
if errorlevel 1 (
  echo Installation failed. Check the network and run this file again.
  pause
  exit /b 1
)
:run
"%china_search_python%" -X utf8 "%~dp0scripts\china_search.py" ui %*
if errorlevel 1 pause

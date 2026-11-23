@echo off
setlocal
title China Search Tunnel
"%~dp0.venv\Scripts\python.exe" -X utf8 "%~dp0scripts\private_plugin.py" run %*
set "china_search_tunnel_exit=%errorlevel%"
if not "%china_search_tunnel_exit%"=="0" pause
exit /b %china_search_tunnel_exit%

@echo off
cd /d "%~dp0"
call make.cmd run --open
if errorlevel 1 pause

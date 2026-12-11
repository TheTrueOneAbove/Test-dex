@echo off
cd /d "%~dp0"
python dex.py
if errorlevel 1 pause

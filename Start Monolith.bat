@echo off
cd /d "%~dp0"
python monolith.py
if errorlevel 1 pause

@echo off
REM SYNWAVE-RF-ANALYZER - written by SYNWAVE-DOCS/tools/sync_ci_tools.py
cd /d "%~dp0"
ctest --test-dir build -C Debug --output-on-failure
if errorlevel 1 exit /b 1
python -m unittest discover -s tests -v
if errorlevel 1 exit /b 1

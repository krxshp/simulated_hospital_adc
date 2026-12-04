@echo off
REM Start the 10 simulated ADC cabinets (run after run_hms.bat is up)
cd /d "%~dp0"
call .venv\Scripts\activate.bat
python -m sim %*

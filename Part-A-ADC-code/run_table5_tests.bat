@echo off
REM Run Deliverable 3 Table 5 (T-ADC-01..06) against this ADC code and a live HMS.
cd /d "%~dp0"
if not exist .venv python -m venv .venv
call .venv\Scripts\activate.bat
pip install -q -r requirements.txt
python -m adc.table5_tests
pause

@echo off
REM Start the Hospital Monitoring System (dashboard at http://127.0.0.1:8000)
cd /d "%~dp0"
if not exist .venv (
  py -3 -m venv .venv || python -m venv .venv
)
call .venv\Scripts\activate.bat
pip install -q -r requirements.txt
python -m hms --reset %*

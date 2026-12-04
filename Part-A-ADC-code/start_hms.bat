@echo off
REM Start the Hospital Monitoring System on http://127.0.0.1:8000 and open it in the browser.
setlocal
cd /d "%~dp0"

if exist "%~dp0Part-B-HMS-code\" (
  set "HMS_DIR=%~dp0Part-B-HMS-code"
  set "ADC_DIR=%~dp0"
) else if exist "%~dp0..\Part-B-HMS-code\" (
  set "HMS_DIR=%~dp0..\Part-B-HMS-code"
  set "ADC_DIR=%~dp0"
) else (
  echo Could not find Part-B-HMS-code.
  exit /b 1
)

cd /d "%ADC_DIR%"
if not exist .venv (
  py -3 -m venv .venv || python -m venv .venv
)
call .venv\Scripts\activate.bat
pip install -q -r "%ADC_DIR%requirements.txt"

start /b cmd /c "for /L %%i in (1,1,60) do (python -c ""import socket,sys; s=socket.socket(); s.settimeout(0.5); sys.exit(0 if s.connect_ex(('127.0.0.1',8000))==0 else 1)"" >nul 2>&1 && (start """" http://127.0.0.1:8000 & exit /b 0) || ping -n 2 127.0.0.1 >nul)"

cd /d "%HMS_DIR%"
python -m hms --reset %*

@echo off
REM Start one ADC cabinet (1-10) on http://127.0.0.1:810N and open it in the browser.
setlocal
cd /d "%~dp0"

if exist "%~dp0adc\" (
  set "ADC_DIR=%~dp0"
) else if exist "%~dp0..\Part-A-ADC-code\adc\" (
  set "ADC_DIR=%~dp0..\Part-A-ADC-code\"
) else (
  echo Could not find the adc package.
  exit /b 1
)

if "%~1"=="" (
  echo Usage: adc.bat ^<cabinet-number 1-10^> [extra options]
  exit /b 1
)

set "CAB=%~1"
set /a "CAB_NUM=%CAB%" 2>nul
if %CAB_NUM% LSS 1 (
  echo Error: cabinet number must be an integer from 1 to 10.
  exit /b 1
)
if %CAB_NUM% GTR 10 (
  echo Error: cabinet number must be an integer from 1 to 10.
  exit /b 1
)

set /a "PORT=8100+%CAB_NUM%"

cd /d "%ADC_DIR%"
if not exist .venv (
  py -3 -m venv .venv || python -m venv .venv
)
call .venv\Scripts\activate.bat
pip install -q -r "%ADC_DIR%requirements.txt"

start /b cmd /c "for /L %%i in (1,1,60) do (python -c ""import socket,sys; s=socket.socket(); s.settimeout(0.5); sys.exit(0 if s.connect_ex(('127.0.0.1',%PORT%))==0 else 1)"" >nul 2>&1 && (start """" http://127.0.0.1:%PORT% & exit /b 0) || ping -n 2 127.0.0.1 >nul)"

shift
set "EXTRA="
:loop
if "%~1"=="" goto run
set "EXTRA=%EXTRA% %~1"
shift
goto loop

:run
python -m adc --cabinet %CAB_NUM% --port %PORT% %EXTRA%

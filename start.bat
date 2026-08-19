@echo off
REM Launches the app without depending on "python" being on PATH.
REM my_env is the venv holding this app's pinned dependencies; the bare
REM interpreter at F:\pyver\py313 has none of them installed.

set PY=F:\Ctsgpyprojects\my_env\Scripts\python.exe

if not exist "%PY%" (
    echo Could not find the Python environment at:
    echo     %PY%
    echo.
    echo Recreate it with:
    echo     F:\pyver\py313\python.exe -m venv F:\Ctsgpyprojects\my_env
    echo     F:\Ctsgpyprojects\my_env\Scripts\python.exe -m pip install -r requirements.txt
    pause
    exit /b 1
)

cd /d "%~dp0"
echo Starting Sentiment Insights ^(first run can take a minute^)...
"%PY%" run.py %*
pause

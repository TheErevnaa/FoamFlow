@echo off
setlocal
REM Launch the FoamFlow GUI. Location-independent: %~dp0 is this script's folder.
REM Override the interpreter by setting FOAMFLOW_PYTHON to a python.exe path.
cd /d "%~dp0"

if defined FOAMFLOW_PYTHON (
    "%FOAMFLOW_PYTHON%" -m foamflow.main
    goto :end
)

where py >nul 2>&1
if %errorlevel%==0 (
    py -3 -m foamflow.main
    goto :end
)

python -m foamflow.main

:end
endlocal

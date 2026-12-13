@echo off
REM Launch the FoamFlow GUI. Location-independent: %~dp0 is this script's folder.
REM Interpreter choice, first match wins:
REM   1. FOAMFLOW_PYTHON (env var, full path to a python.exe) - override for testing
REM   2. the project's Pixi env  .pixi\envs\default\python.exe  (no pixi CLI needed)
REM   3. "pixi run gui" when pixi is on PATH (creates/updates the env first)
REM   4. Anaconda fallback, as before
cd /d "%~dp0"
setlocal
if defined FOAMFLOW_PYTHON (
    if exist "%FOAMFLOW_PYTHON%" (
        echo FoamFlow: using FOAMFLOW_PYTHON "%FOAMFLOW_PYTHON%"
        "%FOAMFLOW_PYTHON%" -m foamflow.main %*
        exit /b
    )
    echo FoamFlow: FOAMFLOW_PYTHON "%FOAMFLOW_PYTHON%" not found, ignoring it
)
if exist "%~dp0.pixi\envs\default\python.exe" (
    echo FoamFlow: using Pixi env "%~dp0.pixi\envs\default\python.exe"
    "%~dp0.pixi\envs\default\python.exe" -m foamflow.main %*
    exit /b
)
where pixi >nul 2>&1
if not errorlevel 1 (
    echo FoamFlow: using "pixi run gui"
    pixi run gui %*
    exit /b
)
echo FoamFlow: using Anaconda %USERPROFILE%\anaconda3\python.exe
%USERPROFILE%\anaconda3\python.exe -m foamflow.main %*

@echo off
REM Regenerates all compiled UI files (_ui.py) and resources from .ui/.qrc sources.
REM Run this after pulling UI changes, then restart FOAMFlow.
cd /d "%~dp0"
python convertUi.py -f
if errorlevel 1 (
    echo.
    echo ERROR: conversion failed. Make sure PySide6 is installed in this Python:
    echo   pip install PySide6
)
echo.
pause

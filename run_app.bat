@echo off
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
    echo Missing .venv\Scripts\python.exe
    echo Rebuild the virtual environment before starting the app.
    pause
    exit /b 1
)
".venv\Scripts\python.exe" -m streamlit run app.py
pause

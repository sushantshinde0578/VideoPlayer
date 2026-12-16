@echo off
rem Runs VideoEditor from source. Creates the Python environment on first use.
setlocal
cd /d "%~dp0"
if not exist .venv\Scripts\python.exe (
    python -m venv .venv || exit /b 1
    .venv\Scripts\python -m pip install -r requirements.txt || exit /b 1
)
set PYTHONPATH=src
.venv\Scripts\python -m videoeditor %*

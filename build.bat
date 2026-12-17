@echo off
rem Tests, packages and smoke-tests VideoEditor. Stops at the first failure.
setlocal
cd /d "%~dp0"
set PY=.venv\Scripts\python
if not exist ffmpeg\ffmpeg.exe (
    echo FFmpeg is missing. See "Run from source" in README.md.
    exit /b 1
)
if not exist .venv\Scripts\python.exe python -m venv .venv || exit /b 1
%PY% -m pip install -q -r requirements-dev.txt || exit /b 1
%PY% -m pytest tests/unit tests/service tests/ui -q || exit /b 1
%PY% -m PyInstaller VideoEditor.spec --noconfirm || exit /b 1
start "" /wait dist\VideoEditor.exe --smoke-test
if errorlevel 1 (
    echo The packaged app failed its smoke test. See %%APPDATA%%\VideoEditor\logs
    exit /b 1
)
for %%F in (dist\VideoEditor.exe) do echo Built %%~fF (%%~zF bytes)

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
for %%E in (dist\VideoEditor.exe dist\VideoEditor\VideoEditor.exe) do (
    start "" /wait %%E --smoke-test
    if errorlevel 1 (
        echo %%E failed its smoke test. See %%APPDATA%%\VideoEditor\logs
        exit /b 1
    )
)
rem The installer is optional: it needs Inno Setup 6.
set ISCC=%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe
if not exist "%ISCC%" set ISCC=%LOCALAPPDATA%\Programs\Inno Setup 6\ISCC.exe
for /f %%V in ('%PY% -c "import sys; sys.path.insert(0, 'src'); import videoeditor; print(videoeditor.__version__)"') do set VERSION=%%V
if exist "%ISCC%" (
    "%ISCC%" /Q /DAppVersion=%VERSION% installer\setup.iss || exit /b 1
) else (
    echo Inno Setup 6 not found, so no installer was made.
)
for %%F in (dist\*.exe) do echo Built %%~fF (%%~zF bytes)

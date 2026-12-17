# VideoEditor

A multi-track video editor for Windows 10 and 11 (64-bit). Import video, audio and images, arrange them on
a timeline, add titles, transitions and fades, and export an MP4. It works offline and needs no
administrator rights.

## Run from source

You need Python 3.11 or newer and the FFmpeg tools.

1. Download `ffmpeg-7.1.1-full_build-shared.7z` from
   <https://github.com/GyanD/codexffmpeg/releases/tag/7.1.1>.
2. Copy everything in its `bin` folder except `ffplay.exe` into `ffmpeg\` in this folder, and copy its
   `LICENSE` there as `LICENSE.txt`. FFmpeg is not committed because of its size and licence.
3. Run `run.bat`. The first run creates a Python environment in `.venv`.

## Test

```
.venv\Scripts\python -m pip install -r requirements-dev.txt
.venv\Scripts\python -m pytest
```

The first run generates small sample clips in `tests\media`.

## Build

Run `build.bat`. It installs the development tools, runs the tests, packages the app and checks that the
result starts. It stops at the first failure.

| Result in `dist` | Use |
|---|---|
| `VideoEditor\` | The app as a folder; opens in about a second |
| `VideoEditor.exe` | The same app as one portable file; takes about 6 seconds to open |
| `VideoEditor-<version>-setup.exe` | Installer, made only if [Inno Setup 6](https://jrsoftware.org/isinfo.php) is installed |

## Where things are

| Path | Contents |
|---|---|
| `src\videoeditor\domain` | Project model and rules; plain Python with no Qt or FFmpeg |
| `src\videoeditor\commands` | Every edit, as an undoable command |
| `src\videoeditor\services` | FFmpeg, decoding, compositing, audio, export, files |
| `src\videoeditor\controllers` | Connects the interface to the layers below |
| `src\videoeditor\ui` | Windows, panels and dialogs |
| `docs\PRD.md` | Requirements |
| `docs\decisions.md` | Decisions, and where the app differs from the PRD |
| `docs\progress.md` | Milestone status |
| `docs\shortcuts.md` | Keyboard shortcuts |

Settings, logs, autosaves and thumbnails are stored in `%APPDATA%\VideoEditor`.

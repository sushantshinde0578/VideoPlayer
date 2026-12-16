# VideoEditor: Product Requirements and Technical Specification

Version: 1.0
Status: Ready for development
Audience: Claude Code (primary), and the developer reviewing its work

This document supersedes `video-editor-spec.md`. Where the two differ, this document wins.

---

## 0. How to use this document

- Build in the milestone order in Section 14. Do not start a later milestone until the current one passes its exit criteria.
- Every requirement has an ID (for example `FR-TL-03`). Reference IDs in commit messages and test names.
- Where this document says "decide", propose the option, explain the trade-off, and wait for approval before implementing.
- If a requirement is impossible or unreasonably hard, say so, propose a simpler version, and record the decision in `docs/decisions.md`.

---

## 1. Product summary

VideoEditor is a non-linear video editor for Windows 10 and 11 (64-bit). A user double-clicks `VideoEditor.exe`, imports video, audio, and image files, arranges them on a multi-track timeline, adds transitions, titles, and basic audio and visual adjustments, and exports an MP4 file.

**Non-goals for version 1.0:**
- macOS and Linux builds (the code should avoid Windows-only APIs where practical, but no testing is required there)
- Real-time collaboration
- Cloud storage or accounts
- Professional color grading, motion tracking, or multicam (these are Phase 3)

---

## 2. Users and key scenarios

| Persona | Goal |
|---|---|
| Hobbyist creator | Cut a phone recording into a short YouTube video with a title and background music |
| Small business owner | Make a 60-second promo from clips and a logo image |
| Developer (tester) | Verify that the app works and that exports are correct |

**Primary scenario (must work in MVP):**
1. Launch the app and create a new project at 1920x1080, 30 fps.
2. Drag three MP4 clips and one MP3 file from Explorer into the bin.
3. Drag the clips onto the video track and the MP3 onto the audio track.
4. Trim the first clip, split the second, and add a cross-dissolve between clips 1 and 2.
5. Add a title at the start.
6. Export as 1080p MP4 and open the result in a media player.

---

## 3. Technology stack

| Layer | Choice | Reason |
|---|---|---|
| Language | Python 3.11 or newer | Developer familiarity, fast development |
| GUI | PySide6 (Qt 6) | Native-looking Windows UI, mature widgets, good video widget support |
| Media I/O | FFmpeg and ffprobe binaries, called as subprocesses | Handles every codec; well-documented; bundlable |
| Frame decoding for preview | FFmpeg raw frames piped to Python (`rawvideo`, `rgba` or `rgb24`) | Predictable, no Python codec bindings needed |
| Audio playback | `sounddevice` (PortAudio) fed with decoded PCM | Low-latency, pure-Python install |
| Settings | JSON file in `%APPDATA%\VideoEditor` | Simple, human-readable |
| Testing | pytest, pytest-qt | Standard tooling |
| Packaging | PyInstaller (one-file, windowed) | Produces a single `.exe` |
| Installer (optional, Milestone 7) | Inno Setup | Adds Start menu entry and uninstaller |

**Version policy:** At project start, install the latest stable release of each library and pin exact versions in `requirements.txt`. Record the versions in `docs/decisions.md`. Do not upgrade major versions without approval.

**Dependencies to avoid:** Any library that requires a compiler on the user's machine, and anything that needs a system-wide FFmpeg.

---

## 4. Architecture

### 4.1 Layers

```
+--------------------------------------------------+
|  UI layer (PySide6 widgets)                      |
|  MainWindow, Bin, Timeline view, Preview,        |
|  Inspector, Export dialog, Settings dialog       |
+---------------------+----------------------------+
                      | signals / commands
+---------------------v----------------------------+
|  Application layer                               |
|  ProjectController, CommandStack (undo/redo),    |
|  PlaybackController, ExportController,           |
|  AutosaveService                                 |
+---------------------+----------------------------+
                      |
+---------------------v----------------------------+
|  Domain layer (pure Python, no Qt imports)       |
|  Project, Sequence, Track, Clip, Asset,          |
|  Effect, Keyframe, Transition, TimeRange         |
+---------------------+----------------------------+
                      |
+---------------------v----------------------------+
|  Infrastructure layer                            |
|  FFmpegRunner, FFprobeService, FrameCache,       |
|  ProjectStorage (JSON), SettingsStore, Logger,   |
|  ThumbnailService, AudioEngine                   |
+--------------------------------------------------+
```

**Rules:**
- The domain layer imports nothing from Qt, FFmpeg, or the file system. It must be testable with plain pytest.
- The UI never calls FFmpeg directly. It calls controllers, which call infrastructure services.
- All edits go through commands (Section 6.3), never by mutating the model from the UI.

### 4.2 Threading model

- **UI thread:** all widget work, command execution, and model updates.
- **Worker threads (QThreadPool):** media probing, thumbnail generation, frame decoding for preview, and audio decoding.
- **Export process:** a separate FFmpeg subprocess, monitored by a worker thread that parses `-progress pipe:1` output.
- Workers communicate results back to the UI through Qt signals. Never touch widgets from a worker.
- Cancellable tasks take a `threading.Event` and check it between chunks.

### 4.3 Directory layout

```
VideoEditor/
├── README.md
├── requirements.txt
├── requirements-dev.txt
├── VideoEditor.spec              # PyInstaller spec
├── build.bat                     # One-step build: test, then package
├── run.bat                       # Run from source
├── docs/
│   ├── PRD.md                    # This document
│   ├── decisions.md              # Architecture decision log
│   └── shortcuts.md              # Keyboard shortcuts reference
├── ffmpeg/
│   ├── ffmpeg.exe                # Bundled, not committed if license is a concern (see 15)
│   └── ffprobe.exe
├── assets/
│   ├── icon.ico
│   ├── theme/dark.qss
│   └── fonts/
├── src/videoeditor/
│   ├── __init__.py
│   ├── __main__.py               # Entry point
│   ├── app.py                    # QApplication setup, logging, crash handler
│   ├── domain/
│   │   ├── time.py               # Rational time helpers
│   │   ├── model.py              # Project, Sequence, Track, Clip, Asset
│   │   ├── effects.py            # Effect and Keyframe types
│   │   ├── transitions.py
│   │   └── validation.py
│   ├── commands/
│   │   ├── base.py               # Command interface, CommandStack
│   │   ├── timeline_cmds.py      # Insert, move, trim, split, delete
│   │   ├── property_cmds.py      # Set clip property, keyframes
│   │   └── project_cmds.py
│   ├── services/
│   │   ├── ffmpeg_runner.py
│   │   ├── ffprobe.py
│   │   ├── frame_cache.py
│   │   ├── thumbnails.py
│   │   ├── audio_engine.py
│   │   ├── export.py             # Builds FFmpeg command from a Sequence
│   │   ├── autosave.py
│   │   ├── project_storage.py    # JSON read/write and schema migration
│   │   └── settings.py
│   ├── ui/
│   │   ├── main_window.py
│   │   ├── start_screen.py
│   │   ├── bin_panel.py
│   │   ├── timeline/
│   │   │   ├── timeline_view.py
│   │   │   ├── track_widget.py
│   │   │   ├── clip_item.py
│   │   │   └── ruler.py
│   │   ├── preview_panel.py
│   │   ├── inspector_panel.py
│   │   ├── export_dialog.py
│   │   ├── settings_dialog.py
│   │   ├── shortcuts_dialog.py
│   │   └── dialogs/
│   └── resources.py
├── tests/
│   ├── unit/                     # Domain and commands, no Qt
│   ├── service/                  # FFmpeg-dependent, uses test media
│   ├── ui/                       # pytest-qt
│   ├── e2e/                      # Full export checks with ffprobe
│   └── media/                    # Small sample files (under 5 MB total)
└── scripts/
    └── make_test_media.bat       # Generates synthetic test clips with FFmpeg
```

---

## 5. Domain model

### 5.1 Time

- All timeline positions and durations are stored as **integer frame counts** relative to the sequence frame rate, or as `fractions.Fraction` seconds where the frame rate is non-integer (for example 29.97 fps = `30000/1001`).
- Never store time as floats. Convert to float only for display or for FFmpeg arguments, and format timecode from integer frames.
- Timecode display: `HH:MM:SS:FF` for integer rates, `HH:MM:SS;FF` (drop-frame) only if drop-frame support is added later.

### 5.2 Entities

```
Project
  id: str (uuid4)
  name: str
  schema_version: int
  created_at, modified_at: ISO-8601 str
  settings: ProjectSettings
  assets: dict[str, Asset]         # keyed by asset id
  sequence: Sequence               # single sequence in v1.0

ProjectSettings
  width: int, height: int
  fps: Fraction
  sample_rate: int                 # default 48000
  audio_channels: int              # default 2

Asset
  id: str
  path: str                        # absolute path at import time
  relative_hint: str               # path relative to project file, for relinking
  kind: Literal["video", "audio", "image"]
  duration_frames: int | None      # None for images until set
  width, height: int | None
  fps: Fraction | None
  has_audio: bool
  codec: str | None
  file_size: int
  file_mtime: float                # used to detect changed files

Sequence
  tracks: list[Track]              # ordered top to bottom for video, bottom to top for audio

Track
  id: str
  kind: Literal["video", "audio", "text"]
  name: str
  muted: bool
  locked: bool
  visible: bool                    # video tracks only
  volume: float                    # 0.0 to 2.0, audio tracks
  clips: list[Clip]                # sorted by start, no overlaps

Clip
  id: str
  asset_id: str | None             # None for text clips
  start: int                       # timeline position, frames
  duration: int                    # frames on timeline
  source_in: int                   # frames into the asset
  speed: Fraction                  # default 1
  volume: float                    # audio and video clips
  opacity: float                   # 0.0 to 1.0
  position: tuple[float, float]    # normalised offset from center, -1..1
  scale: float                     # 1.0 = fit to frame
  rotation: float                  # degrees
  crop: tuple[int, int, int, int]  # left, top, right, bottom in source pixels
  fade_in: int                     # frames
  fade_out: int                    # frames
  text: TextProps | None           # only for text clips
  keyframes: dict[str, list[Keyframe]]   # property name -> keys (Phase 2)
  transition_in: Transition | None

Transition
  kind: Literal["cross_dissolve", "fade_black", "fade_white"]
  duration: int                    # frames, overlaps the previous clip

TextProps
  content: str
  font_family: str
  font_size: int
  color: str                       # hex, #RRGGBB or #AARRGGBB
  background: str | None
  align: Literal["left", "center", "right"]
  position: tuple[float, float]

Keyframe                           # Phase 2
  time: int                        # frames, relative to clip start
  value: float
  easing: Literal["linear", "ease_in", "ease_out", "ease_in_out", "hold"]
```

### 5.3 Invariants (must be enforced in the domain layer)

1. Clips on a track never overlap. Any command that would create an overlap is rejected with a `ValidationError`.
2. `duration > 0`, `source_in >= 0`, `start >= 0`.
3. `source_in + duration * speed <= asset.duration_frames` for video and audio clips (images are exempt).
4. A transition's duration must not exceed the shorter of the two adjacent clips, and the transition sits at the start of the later clip.
5. Track kinds match clip kinds: text clips only on text or video tracks, audio clips only on audio tracks.
6. Keyframe times are sorted and unique per property.

---

## 6. Core behaviours

### 6.1 Project lifecycle

- New project: opens the New Project dialog (name, location, resolution preset, frame rate).
- Open: `.vedit` files are JSON. On load, run schema migration if `schema_version` is older than current.
- Save: write to a temporary file in the same folder, then rename over the original. This prevents corruption if the app is killed mid-save.
- Unsaved changes: prompt on close, quit, and open-another-project.
- Autosave: every 60 seconds if the project is dirty, write to `%APPDATA%\VideoEditor\autosave\<project_id>.vedit.bak`. Remove the backup after a successful manual save.
- Recovery: on startup, if a backup is newer than the project file, offer to restore it.

### 6.2 Media probing

- Run `ffprobe -v error -print_format json -show_format -show_streams <path>` on import.
- Extract: duration, width, height, fps (`r_frame_rate` as a fraction), audio presence, codec names.
- Unsupported or corrupt files: show a message with the ffprobe error, do not add to the bin.
- Probing runs on a worker thread. The bin shows a placeholder until probing completes.

### 6.3 Command pattern (undo and redo)

Every user edit is a `Command` object:

```python
class Command(Protocol):
    description: str
    def do(self, project: Project) -> None: ...
    def undo(self, project: Project) -> None: ...
    def merge_with(self, other: "Command") -> bool: ...   # for coalescing drags
```

- `CommandStack` holds `undo_stack` and `redo_stack`. Executing a command clears the redo stack.
- Coalesce consecutive property changes during a drag into one undo step.
- Maximum undo depth: 200 steps.
- Commands must not hold references to live UI objects.
- Every command has a unit test for `do` followed by `undo` restoring the exact original state.

### 6.4 Timeline interactions

| Action | Behaviour |
|---|---|
| Drop asset on track | Insert clip at drop position. If the position overlaps, shift later clips right (ripple insert) or refuse (overwrite mode, default: refuse) |
| Drag clip | Move in time. Snap to other clip edges and playhead within 8 screen pixels |
| Drag clip across tracks | Move to the target track if the kind matches; otherwise refuse with a visual cue |
| Drag clip edge | Trim. Respect `source_in` limits. Show source-frame tooltip |
| S key | Split selected clip at playhead. If no clip is selected, split all clips under the playhead on unlocked tracks |
| Delete | Remove selected clips, leaving a gap |
| Shift+Delete (ripple delete) | Remove and close the gap |
| Ctrl+Z / Ctrl+Y | Undo / redo |
| Ctrl+A | Select all clips on unlocked tracks |
| Ctrl+Scroll, +/- | Zoom timeline |
| Click ruler | Move playhead |
| Mouse wheel | Scroll tracks vertically; Shift+wheel scrolls horizontally |

Snapping can be toggled with the N key.

### 6.5 Preview and playback

- Preview shows the composited frame at the playhead, at the sequence resolution, scaled to fit the panel.
- Playback loop:
  1. A decoder worker runs FFmpeg with `-ss <time> -i <file> -frames:v N -f rawvideo -pix_fmt rgb24 pipe:1` for the active clip(s) at the playhead.
  2. Frames are cached in `FrameCache` (LRU, default budget 512 MB, configurable).
  3. A 60 Hz UI timer picks the frame for the current playhead time.
- If decoding cannot keep up, drop frames and keep audio in sync. Audio is the master clock.
- Audio preview: mix active audio clips with the AudioEngine. Preview mixing is approximate; the export is authoritative.
- Preview quality setting: Full, Half, Quarter resolution. Default Half.
- Text clips render in the preview using Qt painting over the composited frame.

**Accepted limitation for MVP:** Preview composites at most two overlapping video clips (for cross-dissolve). Additional layers are shown as the top-most visible clip only. Full multi-layer preview is Phase 2.

### 6.6 Export pipeline

The export service converts a `Sequence` into a single FFmpeg invocation.

**Approach:**
1. Build a list of visual segments and audio segments from the sequence.
2. For each clip, produce filter graph nodes:
   - Video: `trim`, `setpts`, `scale`, `crop`, `format=rgba` where needed, `fade`, `colorchannelmixer` or `overlay` for opacity.
   - Audio: `atrim`, `asetpts`, `volume`, `afade`, `adelay` to place on the timeline.
3. Stack video clips with `overlay` and `enable='between(t,start,end)'` so that each track is composited in order.
4. Transitions: `xfade` for cross dissolve between two adjacent clips.
5. Text: `drawtext` with `fontfile` pointing to a bundled font.
6. Audio: `amix` per track, then mix tracks with `amix` and apply the track volume.
7. Output: `-c:v libx264 -preset medium -crf <from preset> -pix_fmt yuv420p -c:a aac -b:a 192k -movflags +faststart`.

**Hardware encoding (Phase 2):** Swap `libx264` for `h264_nvenc`, `h264_qsv`, or `h264_amf` after detecting the GPU, with `libx264` as the fallback.

**Progress:** run FFmpeg with `-progress pipe:1 -nostats`, parse `out_time_us`, divide by the sequence duration to compute percent.

**Cancellation:** terminate the FFmpeg process, wait up to 5 seconds, then kill it. Delete the partial output file.

**Large timelines:** if the filter graph exceeds 200 inputs, export in segments and concatenate with the concat demuxer. This is a Phase 2 optimisation; MVP may show a warning for timelines with more than 100 clips.

**Export presets (MVP):**

| Preset | Resolution | Video bitrate target | CRF | Audio |
|---|---|---|---|---|
| 720p | 1280x720 | 5 Mbps | 23 | AAC 128k |
| 1080p | 1920x1080 | 10 Mbps | 21 | AAC 192k |
| 4K | 3840x2160 | 35 Mbps | 22 | AAC 256k |

Frame rate defaults to the project setting. Custom settings allow override of resolution, fps, and CRF.

### 6.7 Thumbnails

- Video: one frame at the clip's midpoint, cached as a 160x90 PNG in `%APPDATA%\VideoEditor\cache\thumbs\<hash>.png`.
- Audio: waveform rendered as a 160x40 PNG from `ffmpeg -filter_complex showwavespic`.
- Images: the image scaled down to the thumbnail size.
- Cache key: hash of asset path, file size, and mtime.

### 6.8 Missing media

- On project open, check each asset's path. If missing, mark the asset offline (red icon in the bin) and show its clips with a hatched overlay.
- Right-click an offline asset, choose Relink, pick a new file. All clips referencing the old asset id keep working.

---

## 7. Feature requirements

Priority: **M** = MVP, **P2** = Phase 2, **P3** = Phase 3.

### 7.1 Project

| ID | Requirement | Pri |
|---|---|---|
| FR-PRJ-01 | Create a new project with name, location, resolution, and frame rate | M |
| FR-PRJ-02 | Open and save `.vedit` project files | M |
| FR-PRJ-03 | Save As | M |
| FR-PRJ-04 | Recent projects list on start screen (last 10) | M |
| FR-PRJ-05 | Prompt to save unsaved changes on close and open | M |
| FR-PRJ-06 | Autosave backup every 60 seconds when dirty | M |
| FR-PRJ-07 | Crash recovery prompt on startup | M |
| FR-PRJ-08 | Schema versioning with migration hook | M |
| FR-PRJ-09 | Project settings dialog (resolution, fps, sample rate) | M |

### 7.2 Media bin

| ID | Requirement | Pri |
|---|---|---|
| FR-BIN-01 | Import MP4, MOV, MKV, AVI, WEBM, MP3, WAV, AAC, M4A, PNG, JPG | M |
| FR-BIN-02 | Import via file dialog (multi-select) | M |
| FR-BIN-03 | Import via drag and drop from Explorer | M |
| FR-BIN-04 | Show thumbnail, name, duration, resolution, and codec per asset | M |
| FR-BIN-05 | Sort and filter by name and kind | M |
| FR-BIN-06 | Show offline media and relink | M |
| FR-BIN-07 | Remove asset from bin (refused if used on timeline, with a list of clips) | M |
| FR-BIN-08 | Create bins (folders) to organise assets | P2 |
| FR-BIN-09 | Show probing progress for imports | M |

### 7.3 Preview

| ID | Requirement | Pri |
|---|---|---|
| FR-PRV-01 | Display the composited frame at the playhead | M |
| FR-PRV-02 | Play, pause, stop | M |
| FR-PRV-03 | Frame step forward and back (, and .) | M |
| FR-PRV-04 | J, K, L shuttle (reverse and forward with speed steps) | M |
| FR-PRV-05 | Timecode display HH:MM:SS:FF | M |
| FR-PRV-06 | Preview resolution setting (Full, Half, Quarter) | M |
| FR-PRV-07 | Audio playback synced to video | M |
| FR-PRV-08 | Loop playback toggle | M |
| FR-PRV-09 | Play in/out range (I and O keys) | P2 |
| FR-PRV-10 | Multi-layer preview beyond two clips | P2 |
| FR-PRV-11 | Dropped-frame indicator in status bar | P2 |

### 7.4 Timeline

| ID | Requirement | Pri |
|---|---|---|
| FR-TL-01 | Add video, audio, and text tracks | M |
| FR-TL-02 | Rename, mute, lock, and hide tracks | M |
| FR-TL-03 | Delete empty tracks | M |
| FR-TL-04 | Drag assets from bin onto tracks | M |
| FR-TL-05 | Move clips in time and between compatible tracks | M |
| FR-TL-06 | Trim clip start and end by dragging edges | M |
| FR-TL-07 | Split clip at playhead (S) | M |
| FR-TL-08 | Delete with gap and ripple delete | M |
| FR-TL-09 | Snapping to edges and playhead (toggle N) | M |
| FR-TL-10 | Zoom and fit to window | M |
| FR-TL-11 | Multi-select with Ctrl and Shift click, rubber-band select | M |
| FR-TL-12 | Undo and redo for all timeline edits | M |
| FR-TL-13 | Copy, cut, paste clips | P2 |
| FR-TL-14 | Ripple edit (trim without gap) | P2 |
| FR-TL-15 | Slip and slide edit | P2 |
| FR-TL-16 | Markers with names and colours | P2 |
| FR-TL-17 | Track height adjustment | M |
| FR-TL-18 | Waveform display on audio clips | M |
| FR-TL-19 | Thumbnails on video clips | P2 |
| FR-TL-20 | Clip speed change (constant speed and reverse) | P2 |

### 7.5 Clip properties and effects

| ID | Requirement | Pri |
|---|---|---|
| FR-FX-01 | Inspector panel shows selected clip properties | M |
| FR-FX-02 | Clip volume (0 to 200 percent) | M |
| FR-FX-03 | Fade in and fade out on clips | M |
| FR-FX-04 | Position, scale, rotation, opacity | M |
| FR-FX-05 | Crop (left, top, right, bottom) | M |
| FR-FX-06 | Cross-dissolve transition | M |
| FR-FX-07 | Fade to black and fade to white transitions | M |
| FR-FX-08 | Keyframes for position, scale, opacity, volume | P2 |
| FR-FX-09 | Easing curves for keyframes | P2 |
| FR-FX-10 | Brightness, contrast, saturation, temperature | P2 |
| FR-FX-11 | LUT import (.cube) and apply | P2 |
| FR-FX-12 | Chroma key (green screen) | P3 |
| FR-FX-13 | Stabilisation | P3 |
| FR-FX-14 | Masks | P3 |

### 7.6 Titles and text

| ID | Requirement | Pri |
|---|---|---|
| FR-TXT-01 | Add text clip on a video or text track | M |
| FR-TXT-02 | Edit text content | M |
| FR-TXT-03 | Font family, size, colour, alignment | M |
| FR-TXT-04 | Background box with colour and opacity | M |
| FR-TXT-05 | Position on frame | M |
| FR-TXT-06 | Preset title styles (3 to 5 built-ins) | P2 |
| FR-TXT-07 | Animated text in and out | P3 |

### 7.7 Audio

| ID | Requirement | Pri |
|---|---|---|
| FR-AUD-01 | Import and play audio clips | M |
| FR-AUD-02 | Clip and track volume | M |
| FR-AUD-03 | Mute track | M |
| FR-AUD-04 | Audio fade in and fade out | M |
| FR-AUD-05 | Level meter during preview | P2 |
| FR-AUD-06 | Pan control per track | P2 |
| FR-AUD-07 | Noise reduction filter | P3 |
| FR-AUD-08 | Auto-ducking of music under dialogue | P3 |

### 7.8 Export

| ID | Requirement | Pri |
|---|---|---|
| FR-EXP-01 | MP4 H.264 export with 720p, 1080p, 4K presets | M |
| FR-EXP-02 | Custom resolution, fps, CRF | M |
| FR-EXP-03 | Progress bar with percent and ETA | M |
| FR-EXP-04 | Cancel export and delete partial file | M |
| FR-EXP-05 | Open output folder when done | M |
| FR-EXP-06 | Export only in/out range | P2 |
| FR-EXP-07 | Hardware encoding (NVENC, QSV, AMF) with fallback | P2 |
| FR-EXP-08 | Export single frame as PNG | P2 |
| FR-EXP-09 | Export audio only (WAV, MP3) | P2 |
| FR-EXP-10 | Preflight warning for offline media or very large timelines | M |
| FR-EXP-11 | Export queue | P3 |

### 7.9 Application shell

| ID | Requirement | Pri |
|---|---|---|
| FR-APP-01 | Single window, dockable panels (bin, preview, inspector, timeline) | M |
| FR-APP-02 | Remember window layout and size between sessions | M |
| FR-APP-03 | Dark theme (default) and light theme | M |
| FR-APP-04 | Settings dialog (cache size, preview quality, autosave interval, scratch folder) | M |
| FR-APP-05 | Keyboard shortcut reference dialog (Help menu, F1) | M |
| FR-APP-06 | About dialog with version | M |
| FR-APP-07 | Open log folder from Help menu | M |
| FR-APP-08 | Startup check that FFmpeg and ffprobe are present; show error if not | M |
| FR-APP-09 | Status bar with project name, dirty flag, and background task status | M |
| FR-APP-10 | Crash handler writes traceback to log and shows a dialog | M |

---

## 8. Keyboard shortcuts (MVP)

| Key | Action |
|---|---|
| Space | Play or pause |
| J / K / L | Reverse / stop / forward |
| Left / Right | Previous / next frame |
| Shift+Left / Right | Previous / next second |
| Home / End | Go to start / end |
| I / O | Set in / out (Phase 2 use) |
| S | Split at playhead |
| Delete | Delete (gap) |
| Shift+Delete | Ripple delete |
| Ctrl+Z | Undo |
| Ctrl+Y or Ctrl+Shift+Z | Redo |
| Ctrl+A | Select all |
| Ctrl+N / Ctrl+O / Ctrl+S / Ctrl+Shift+S | New / open / save / save as |
| Ctrl+I | Import media |
| Ctrl+E | Export |
| N | Toggle snapping |
| + / - | Zoom in / out |
| F1 | Shortcut reference |

All shortcuts must be remappable in a later version. For now, keep them in one table in `ui/shortcuts.py` so the change is easy.

---

## 9. Non-functional requirements

### 9.1 Performance targets (on a mid-range machine: 8-core CPU, 16 GB RAM, SSD)

| Metric | Target |
|---|---|
| Cold start to usable window | Under 4 seconds |
| Import of one 1080p 5-minute MP4 (probe and thumbnail) | Under 3 seconds |
| Timeline drag with 50 clips | Renders at 30 fps or better |
| Preview seek to new position (Half quality) | Under 300 ms for a visible frame |
| Undo or redo | Under 100 ms for timelines up to 200 clips |
| Memory with 30 minutes of footage on the timeline | Under 2 GB RAM, cache included |
| Export 1080p, 1 minute timeline, medium preset | Under 2 minutes on the test machine |

### 9.2 Reliability

- No crash on corrupt, unsupported, or zero-byte media. Show an error, keep running.
- Project save is atomic (write temp, then rename).
- Every unhandled exception is logged with a traceback and shown in a dialog with the log path.
- Any background process (FFmpeg) must be terminated when the app exits.

### 9.3 Logging

- Location: `%APPDATA%\VideoEditor\logs\videoeditor-YYYYMMDD.log`
- Rotation: daily, keep 14 files.
- Levels: INFO for user actions and task start/finish; DEBUG for FFmpeg commands; ERROR for failures.
- Log every FFmpeg command line (with paths) at DEBUG level.
- Never log file contents or personal data beyond file paths.

### 9.4 Usability

- Every action available from the menu bar, toolbar, or keyboard.
- Errors explain what happened and what to do next.
- Tooltips on all icon buttons.
- All dialogs usable from keyboard alone.
- Respect Windows scaling at 100, 125, 150, and 200 percent.

### 9.5 Security and privacy

- No network calls in version 1.0. The app does not phone home.
- No telemetry.
- Project files and logs stay on the user's machine.
- Only run FFmpeg and ffprobe bundled with the app (resolve paths relative to the executable, not the PATH).
- Validate that a relink target is a readable media file before accepting it.

### 9.6 Compatibility

- Windows 10 version 21H2 or later, and Windows 11, both 64-bit.
- Works on machines without a dedicated GPU (software encode fallback).
- Works without administrator rights. Install to a user folder if an installer is built.

---

## 10. Testing strategy

### 10.1 Test pyramid

| Layer | Tooling | What it covers | Target |
|---|---|---|---|
| Unit | pytest | Domain invariants, time maths, commands and undo, project JSON round-trip, validation | 90% line coverage in `domain/` and `commands/` |
| Service | pytest with real FFmpeg | Probing, thumbnails, frame decode, export command builder | Each service has happy path and failure path tests |
| UI | pytest-qt | Import dialog, drag from bin to track, split with S, undo button, export dialog flow | Every M-priority UI flow |
| End to end | pytest + ffprobe | Build a known timeline, export, verify duration, resolution, fps, and audio stream presence | At least 5 reference timelines |
| Manual | Checklist (Section 10.4) | Feel, visual quality, Windows integration, packaged exe | Run before each release |

### 10.2 Test media

Created by `scripts/make_test_media.bat` using FFmpeg's test sources:

| File | Content | Purpose |
|---|---|---|
| `test_1080p_5s.mp4` | Colour bars, 1920x1080, 30 fps, 5 s, with 440 Hz tone | Standard video with audio |
| `test_720p_3s_noaudio.mp4` | Moving gradient, 1280x720, 25 fps, 3 s | Video without audio |
| `test_4k_2s.mp4` | 3840x2160, 2 s | Resolution and performance |
| `test_vfr.mkv` | Variable frame rate MKV | Robustness |
| `test_tone.wav` | 48 kHz stereo tone, 10 s | Audio clip |
| `test_logo.png` | 512x512 PNG | Image clip |
| `test_corrupt.mp4` | Truncated file | Error handling |
| `test_29.97.mp4` | 30000/1001 fps | Rational frame rate |

### 10.3 Required tests per feature

Every feature in Section 7 must have at least:
- One happy-path test
- One failure-path test (bad input, missing file, invalid state)
- One undo test if the feature edits the project

Test names reference the requirement ID, for example `test_FR_TL_07_split_at_playhead_creates_two_clips`.

### 10.4 Manual release checklist

- [ ] Fresh install on a clean Windows VM runs without Python installed
- [ ] Double-click exe opens within 4 seconds
- [ ] Import, edit, export primary scenario (Section 2) completes
- [ ] Exported file plays in VLC and Windows Media Player
- [ ] Killing the app mid-edit offers recovery on next launch
- [ ] Offline media relink works
- [ ] Undo and redo through 20 edits
- [ ] Cancel export mid-way leaves no partial file
- [ ] Dark and light themes both readable
- [ ] 125 and 150 percent scaling layouts do not clip controls
- [ ] Shortcut reference dialog matches Section 8
- [ ] Log file created and contains the session

### 10.5 Build gate

`build.bat` runs, in order:
1. `pip install -r requirements-dev.txt`
2. `pytest tests/unit tests/service tests/ui -q`
3. Stop if any test fails
4. `pyinstaller VideoEditor.spec --noconfirm`
5. Run `dist\VideoEditor.exe --smoke-test` (starts, creates a project in memory, exits with code 0)
6. Print the path and size of the built exe

---

## 11. Packaging

### 11.1 PyInstaller

- Mode: `--onefile --windowed`
- Icon: `assets/icon.ico`
- Bundled data: `ffmpeg/ffmpeg.exe`, `ffmpeg/ffprobe.exe`, `assets/`
- Version info resource file generated from `src/videoeditor/__init__.py`
- Exclude unused Qt modules (WebEngine, 3D, Multimedia) to reduce size. Target exe size: under 150 MB.
- At runtime, resolve bundled files with `sys._MEIPASS` when frozen, and with the source folder otherwise.

### 11.2 Installer (Milestone 7)

- Inno Setup script `installer/setup.iss`
- Installs to `%LOCALAPPDATA%\Programs\VideoEditor` (no admin rights needed)
- Creates Start menu shortcut and optional desktop shortcut
- Adds uninstall entry
- Optional code signing (decision: defer until distribution is planned)

### 11.3 Versioning

- Semantic versioning: `MAJOR.MINOR.PATCH`, starting at `0.1.0`
- Version stored in `src/videoeditor/__init__.py`
- Release tag: `v<version>`, with the exe attached to the release

---

## 12. Dependencies (initial)

Runtime:
- PySide6
- sounddevice
- numpy (audio buffers and waveform data)
- Pillow (thumbnail resizing)

Development:
- pytest
- pytest-qt
- pyinstaller

External binaries (bundled):
- FFmpeg (version 6.x or 7.x, full build with libx264 and the drawtext filter). Record the exact build in `docs/decisions.md`.
- ffprobe (same build)

---

## 13. Error handling catalogue

| Situation | Behaviour |
|---|---|
| FFmpeg binary missing at startup | Dialog: "FFmpeg is missing from the application folder. Reinstall VideoEditor." Exit |
| ffprobe fails on import | Message with file name and ffprobe error. Do not add to bin |
| Source file deleted after import | Mark asset offline; clips show hatched overlay |
| Export fails (FFmpeg non-zero exit) | Show last 20 lines of FFmpeg stderr in the error dialog; keep the project unchanged |
| Disk full during export | Detected from FFmpeg output or write error; delete partial file; message to user |
| Project file corrupt on open | Offer to open the autosave backup if it exists; otherwise show error and do not modify the file |
| Project from newer app version | Refuse to open, explain that the app needs updating |
| Command would break an invariant | Reject with a status bar message; no change to project |
| Unhandled exception | Log, show dialog with log path, keep app running if possible |

---

## 14. Milestones and exit criteria

Each milestone ends with tests passing, a short summary in `docs/progress.md`, and a commit tagged `m<n>-complete`.

### Milestone 0: Foundation
- Repo structure as in Section 4.3
- `requirements.txt`, `requirements-dev.txt`, `run.bat`, `build.bat` skeleton
- Blank PySide6 main window that opens and closes
- Logging configured
- FFmpeg presence check at startup (FR-APP-08)
- **Exit:** `run.bat` opens an empty window; logs appear in `%APPDATA%\VideoEditor\logs`

### Milestone 1: Domain and commands
- Domain model (Section 5), invariants, time helpers
- Command stack with undo and redo
- Timeline commands: insert, move, trim, split, delete, ripple delete
- Project JSON save and load with schema version
- **Exit:** unit tests pass with at least 90% coverage of `domain/` and `commands/`; project round-trip test passes

### Milestone 2: Media services
- FFprobe service with the JSON parsing described in 6.2
- Thumbnail service with disk cache
- Import flow (dialog and drag and drop) into the bin, with probing on worker threads
- Offline detection and relink (FR-BIN-06)
- **Exit:** every file in the test media set imports or fails with the expected message; corrupt file does not crash

### Milestone 3: Timeline UI
- Timeline view with tracks, clips, ruler, playhead
- Drag from bin, move, trim, split, delete, snapping, zoom
- Multi-select
- Waveforms on audio clips
- Undo and redo wired to menu and keys
- **Exit:** UI tests pass for each M-priority timeline interaction in Section 6.4

### Milestone 4: Preview and playback
- Frame decoder service and frame cache
- Preview panel with transport controls and timecode
- Audio engine for synced playback
- Preview quality setting
- **Exit:** playing a 1080p clip for 30 seconds shows no visible stalls on the test machine; scrub latency within target

### Milestone 5: Export
- Export service that builds the FFmpeg graph from the sequence
- Export dialog with presets, custom settings, progress, cancel
- Preflight checks (FR-EXP-10)
- **Exit:** primary scenario (Section 2) exports correctly; e2e tests for five reference timelines pass

### Milestone 6: Titles, transitions, audio polish, and shell
- Text clips with inspector controls
- Cross-dissolve and fade transitions, both in preview and export
- Clip volume, audio fades
- Dark and light themes, window layout persistence
- Settings dialog, shortcuts dialog, about dialog
- Autosave and crash recovery
- **Exit:** all M-priority features in Section 7 are implemented and tested

### Milestone 7: Packaging and release
- PyInstaller spec, `build.bat` full pipeline, smoke test flag
- Manual release checklist (Section 10.4) completed on a clean Windows VM
- Optional Inno Setup installer
- `README.md` with build and run instructions
- **Exit:** `dist\VideoEditor.exe` runs on a machine with no Python installed and completes the primary scenario

### Phase 2 (after 1.0)
Implement the P2 items in Section 7 in this order: hardware encode, keyframes, color and LUT, speed change, proxies, mixer and meters, copy and paste, markers, bins, thumbnails on clips. Plan each as its own milestone with the same exit criteria pattern.

---

## 15. Open decisions

Claude Code should raise these with the developer before the related milestone starts.

| # | Decision | Options | Recommended | Needed by |
|---|---|---|---|---|
| D1 | FFmpeg licence | LGPL build (dynamic linking, no GPL codecs) vs full GPL build | LGPL build unless GPL codecs are needed; check terms if distributing | Milestone 0 |
| D2 | Preview compositing | Two-layer limit (MVP) vs full compositor now | Two-layer limit for MVP | Milestone 4 |
| D3 | Audio playback library | sounddevice vs simpleaudio vs Qt Multimedia | sounddevice | Milestone 4 |
| D4 | Installer | PyInstaller only vs Inno Setup | PyInstaller only until Milestone 7 | Milestone 7 |
| D5 | Code signing | None vs certificate | None for personal use; decide before public release | Release |
| D6 | Default export codec | H.264 only vs H.264 and H.265 | H.264 for MVP; add H.265 in Phase 2 | Milestone 5 |

---

## 16. Glossary

- **Asset:** A source media file imported into the project bin.
- **Clip:** A use of an asset placed on a track, with its own in point, duration, and properties.
- **Sequence:** The timeline, containing tracks. Version 1.0 supports one sequence per project.
- **Ripple:** An edit that moves all later clips to close or make space.
- **Keyframe:** A value of a property at a specific time, with interpolation between keys.
- **Proxy:** A low-resolution copy of a source used for smooth editing.
- **Transition:** An effect that blends two adjacent clips.
- **Offline media:** A clip whose source file cannot be found.

---

## 17. Working agreement for Claude Code

1. Read this document fully before writing code. Confirm the milestone plan back to the developer in a short message.
2. Work one milestone at a time. Do not implement Phase 2 or 3 features early.
3. Keep the domain layer free of Qt and FFmpeg imports. Check this with a test that imports `videoeditor.domain` in a process without PySide6 installed.
4. Write tests with each feature, not after.
5. Ask before adding a dependency, changing the stack, or changing a requirement.
6. Record every architecture choice that differs from this document in `docs/decisions.md`, with the reason.
7. After each milestone, run the full test suite and report: tests passed, tests failed, coverage, and any requirements not yet met.
8. Commit after each green step with a message that names the requirement IDs it covers.
9. If something cannot be done as specified, stop, explain, and propose an alternative. Do not silently drop a requirement.
10. Never commit secrets, user media files, or built binaries to the repository. Keep test media under 5 MB total.

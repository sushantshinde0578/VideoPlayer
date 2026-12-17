# Decision log

Choices that settle an open question in the [PRD](PRD.md) or differ from it. Newest last.

## Agreed with the developer on 2026-12-16, before Milestone 0

**D-01 FFmpeg licence (PRD D1).** Use a GPL build. Export needs `libx264`, which LGPL builds leave out.
Before distributing the app publicly, review the GPL terms: the FFmpeg licence text must ship with it
and its source must be available.

**D-02 Time units.** Every clip time, including `source_in`, is in frames at the *project* frame rate.
An asset stores its length as exact seconds (`duration: Fraction`) in place of `duration_frames`. The PRD
mixed asset frames with timeline frames, which fails for a 25 fps clip in a 30 fps project. Changing the
project frame rate rescales all clips.

**D-03 Transitions.** Clips stay side by side and never overlap. A transition covers the first frames of
the later clip, while the earlier clip plays on from its trimmed-off footage, or holds its last frame if
there is none. Adding a transition never changes the timeline's length. All three kinds need a clip
directly before them; to fade the first clip from black, use its fade in.

**D-04 Milestone order.** The primary scenario includes a title and a cross-dissolve, so it is checked
at the end of Milestone 6, not Milestone 5.

**D-05 Titles.** Qt draws titles for both preview and export. Export overlays them as images instead of
using `drawtext`. Preview and export match, and any installed font works, so `assets/fonts` is not needed.

**D-06 Packaging.** Measure the one-file exe against the 4-second start target, and fall back to a
folder build if it misses. See D-16 for the result.

**D2 to D6 in the PRD:** the recommended options were accepted.

## Made during the build

**D-07 Versions.** Python 3.13.14, PySide6-Essentials 6.12.1, sounddevice 0.5.6, numpy 2.5.5,
Pillow 13.0.0, pytest 9.2.0, pytest-qt 4.5.0, pytest-cov 7.1.0, PyInstaller 6.22.3.
FFmpeg 7.1.1 full shared build from gyan.dev (GitHub release `GyanD/codexffmpeg` 7.1.1).
`PySide6-Essentials` is PySide6 without WebEngine, 3D and Multimedia, which the PRD excludes anyway.
`pytest-cov` was added to measure the coverage target.

**D-08 Immutable model.** Everything except `Project` is a frozen dataclass. Undo restores the earlier
objects, so it is exact by construction, and worker threads can read a project snapshot without locks.

**D-09 One preview thread.** Frames are decoded and composited on one dedicated thread, not the thread
pool, because it owns long-running FFmpeg processes. FFmpeg keeps streaming during playback, so it does
not restart for every frame.

**D-10 Two-layer preview limit (PRD 6.5).** The limit applies to *video* layers. Images and titles need no
decoding, so a logo over a video always shows.

**D-11 Export blends in premultiplied alpha.** `xfade` runs on transparent full-size canvases, so a
transition on an upper track does not black out the tracks below.

**D-12 Export bitrate.** CRF controls quality. The preset's "bitrate target" is applied as the maximum
rate, since x264 cannot aim for a CRF and a bitrate at once.

**D-13 Export presets in other shapes.** A preset sets the short side and keeps the project's shape, so
1080p of a vertical project is 1080x1920.

**D-14 Export file safety.** Export writes `name.mp4.partial` and renames it when complete. Cancelling or
failing never damages an existing file with the same name.

**D-15 Ripple insert.** Dropping a clip on an occupied spot is refused by default, as in the PRD. Holding
Ctrl while dropping at a cut shifts later clips right.

**D-16 Warm decoders.** Starting an FFmpeg process is the slowest part of a seek, so one process per
recently used asset (at most three) is started in advance and waits on stdin for its seek position
(`-/ss pipe:0`, an FFmpeg 7 feature). Median seek at Half quality is 195 ms against a 300 ms target.
Seeks fired with no pause between them outrun the warm process and take roughly 350-550 ms; only the
latest request is drawn, so scrubbing does not queue up.

**D-17 Audio output.** WASAPI is used instead of PortAudio's default (MME), cutting output delay from
about 180 ms to 22 ms. The device stays open between plays because opening it takes about half a second.
If it disappears, playback pauses and devices are looked up again on the next play.

**D-18 Packaging.** The single exe is 107 MB (target under 150 MB) but takes about 6 seconds to open,
because it unpacks about 250 MB each time; the target is 4 seconds. The folder build opens in 1.1 seconds.
The build makes both: the folder is what the installer ships, and the single exe is the portable
option. The installer (80 MB) is built with Inno Setup 6.7.3, a build-time tool only. It installs for the
current user without administrator rights, and uninstalling keeps the data in `%APPDATA%\VideoEditor`.
Nothing is code-signed (PRD decision D5), so Windows SmartScreen may warn about a downloaded copy.

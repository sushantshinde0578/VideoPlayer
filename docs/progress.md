# Progress

Status on 2026-12-17: milestones 0 to 6 are complete. Milestone 7 is waiting for the manual checks below.

Latest full run: 151 tests passed, 0 failed. Coverage is 91% overall and 98% for `domain` and `commands`
(target 90%).

| Milestone | Status | Evidence for the exit criteria |
|---|---|---|
| 0 Foundation | Complete | App starts; logs are written to the data folder |
| 1 Domain and commands | Complete | 57 unit tests; 98% coverage; project round-trip test |
| 2 Media services | Complete | Every test file imports; the corrupt file gives a message |
| 3 Timeline UI | Complete | UI test for each Must-have timeline interaction |
| 4 Preview and playback | Complete | 30 s of 1080p with no dropped frames; seeks within target |
| 5 Export | Complete | Six reference timelines match the preview; primary scenario passes |
| 6 Titles, transitions, shell | Complete | Must-have features implemented and tested |
| 7 Packaging and release | Open | Builds; installer tested; manual checks not done |

## Performance

Measured on an i5-11300H with 16 GB, using a 5-minute 1080p file.

| Measure | Target | Result |
|---|---|---|
| Open the app, folder build | 4 s | 1.1 s |
| Open the app, single exe | 4 s | **About 6 s, misses the target** (D-18) |
| Seek, Half quality | 300 ms | 195 ms median |
| Seeks with no pause between them | 300 ms | **About 350 to 550 ms** (D-16) |
| Export 60 s of 1080p | 120 s | 60 to 79 s |
| Single exe size | 150 MB | 107 MB |

## Left to do for milestone 7

Checked automatically, from source: primary scenario, crash recovery, relink, 20 undos and redos,
cancelled export leaves no partial file, theme contrast, 150% scaling (by screenshot).

Installer, checked on the build machine with silent installs: install, shortcuts, start without Python on
PATH, upgrade while the app is open, and uninstall, which removes the app and keeps user data.

To do by hand (PRD 10.4):

- [ ] Install and run the app on a clean Windows machine without Python, clicking through the installer
- [ ] Do the primary scenario in the packaged app, with real footage and sound
- [ ] Play an exported file in VLC and Windows Media Player
- [ ] Kill the packaged app mid-edit and accept recovery on the next start
- [ ] Look over both themes, and 125% and 150% scaling, on a real screen

## Known limits

- The bundled FFmpeg must be version 7 or later.
- Sound plays on the device that was the Windows default when playback first started. Restart the app to
  switch to another one.
- While a project is open, the preview keeps up to nine idle FFmpeg processes. They end with the app.

# Monolith status

**Round:** verification + polish, 2026-12-27. Finished; pushed to `dev` as `8829cf5` on 2026-12-29. `main` unchanged, no release.
**Test package:** build-41 with the three changed pages swapped in, sent to the owner directly.
**Live release:** build-41 (`7440444`). The fixes below are not in it.

## Results
- Tests: 64 of 64 pass.
- Launch from source: clean with a simulated phone and with none; no log or browser errors.
- Windows build: build-41 passed CI (tests, exe opens its window, install/uninstall). This round's changes have not had a Windows build.
- UI: 7 app pages, stream viewer, capture page, phone reveal, banner and toasts; 3 themes; 1280 and 700 px (viewer 520). No sideways scrolling.
- Design checker: run on every page. Its remaining notes are advisory (undocumented colors, mostly phone models).

## Fixed this round
| File | Fix |
|---|---|
| `monolith.html` | "Running…" shows only once the stream is really running; "Opening…" until then |
| `monolith.html` | Switching from a streaming phone to an idle one no longer says "Stream ended." |
| `monolith.html` | Advanced: example app name no longer cut off |
| `view.html` | Stats, toolbar and sound button more solid, readable over a bright picture |
| `capture.html` | Error text no longer leaves two words alone on the last line |
| all three pages | Hovered main button passes 4.5:1 text contrast with every preset accent |

## Blockers
None.

## Needs real hardware
- Capture card: picture, sound, NV12/YUY2 choice, fps warning.
- Real phone stream: video, sound, keyboard/mouse, Wi-Fi pairing, reconnecting.
- Lossless Scaling: finding it, applying presets, opening it.
- Real Windows + GPU: 3D phone smoothness, whether it pauses when minimised, in-app update.

## Known gaps
- Page messages were checked with a throwaway browser script; the repo has no browser tests.
- 3D phones are built in code, not from model files.

## Next step
Owner tries the test package with a real stream and the capture card. Moving `dev` to `main` publishes a release, so only on the owner's say-so.

# Monolith

Your Android phone's desktop, in its own window on your PC. It replaces Samsung's discontinued DeX for PC app.

- **Desktop:** a separate Android desktop that resizes with the window, like a monitor. Your phone stays usable.
- **Mirror:** shows the phone's screen and turns the phone's display off to save battery.
- **Audio:** the phone's sound plays on your PC and is muted on the phone. Android 12 or newer works as is. On
  Android 11, unlock the phone before you start. Android 10 or older can't share audio, and video still works.
  Switch it off in the panel, or mute it from the viewer. If sound is off, click once inside the window: browsers
  require a click before they play sound, and the window shows a prompt when it's waiting for one.
- **Device:** reads your phone's specs once when it connects.
- **Appearance:** pick an accent color.

## How it works

Monolith has its own streaming pipeline. There is no scrcpy window, SDL or ffmpeg on the PC.

```
phone: screen → hardware H.264 encoder → USB (adb)
PC:    stream.py → WebSocket → view.html → GPU video decoder (WebCodecs) → newest frame on screen
       mouse, touch, keyboard, scroll and window resizes travel back the same way
```

The phone side needs a small program to capture and encode the screen from inside Android. That is
[scrcpy](https://github.com/Genymobile/scrcpy)'s open-source server (Apache-2.0). Everything on the PC side is Monolith's.

### Why a lagging phone doesn't build up delay

Players that queue frames show old pictures when the phone or the USB link stalls, so the delay keeps growing.
Monolith never queues.

- Every packet is timed against the phone's own capture clock. If arrival stays more than 250 ms behind for over half a second (at most once every 3 s), or the
  viewer backs up, Monolith drops the stale pictures, asks the phone for a fresh keyframe and resumes live.
- The viewer decodes with `optimizeForLatency` and draws only the newest decoded frame.
- Audio is Opus, decoded in the viewer into a small buffer that trims itself: it waits for 50 ms, and if it ever
  holds more than 140 ms it skips ahead, so sound can't drift behind either.
- Video is decoded on the GPU when your PC has one, and each frame is copied only a few times in Python.
  At 40 Mbps and 120 fps the relay uses about 5% of one CPU core.

Limits: if a game maxes out the phone's GPU, the phone's encoder slows down, and no PC program can fix that. Lower the
resolution, frame rate or bitrate for heavy games. Monolith keeps the delay from growing; it can't speed up the phone.

## Install

1. Download **Monolith-win64.zip** from the
   [latest release](https://github.com/TheTrueOneAbove/Test-dex/releases/latest) and unzip it.
2. On the phone, turn on **Developer options**, then **USB debugging**, and plug the phone in.
3. Run **Monolith.exe**. You don't need Python. `adb` and the phone-side server are included.

Windows needs Microsoft Edge or Chrome, which Windows already has. Monolith opens its windows with it. If SmartScreen
warns about an unknown app, click **More info › Run anyway**; the exe is unsigned.

### Run from source

Install Python 3 and scrcpy 5.0.1 (`winget install --exact Genymobile.scrcpy`), then run `python monolith.py`.

## Controls

| In the viewer | Does |
| --- | --- |
| Mouse / touch | Click, drag, hover (Desktop mode), right-click = Back (Mirror mode) |
| Wheel | Scroll |
| Keyboard | Real key presses; other layouts and symbols (é, ü) are typed as text |
| Ctrl+V | Pastes your PC clipboard text onto the phone |
| Window edge | Resizing the window resizes the Android desktop (Desktop mode) |
| Bottom edge | Back, Home, Recents, Notifications, mute, performance stats, full screen |

**Not yet:** copying from the phone to the PC clipboard. Ctrl+V pastes your PC clipboard onto the phone.

Tests: `python -m unittest test_monolith`. Every push to `main` builds `Monolith-win64.zip` on GitHub Actions
and publishes it as the latest release.


## Games: mouse and gamepad

- **Game mouse** (mouse button in the bottom bar): the cursor is captured and the phone sees a real Android mouse
  (raw relative motion, buttons, wheel), which launchers like Zalith/Pojav need. Esc releases the cursor; click to take it back.
  WASD and the rest of the keyboard work as before. In Desktop mode Android may attach a virtual mouse to the phone's own
  screen rather than the Desktop display; if the cursor doesn't reach the game there, use Mirror mode.
- **Gamepad**: plug in a PS5/Xbox pad and a gamepad button appears in the bar. It shows up on the phone as an Xbox 360-style pad.

## HDMI capture card (no streaming at all)

Panel → Desktop → *HDMI capture card*. Phone USB-C → HDMI adapter → a USB capture card in the PC: the picture is displayed
untouched at the card's own frame rate, with nothing encoded on the phone. It needs a phone that outputs video over USB-C
and a capture card. This window is view-only; use the phone's own mouse/keyboard, or Wi-Fi adb for the other features.

## Frame generation

Lossless Scaling's frame generation (LSFG) is a paid product whose DLL can't be redistributed and can't hook a browser
canvas. If you own Lossless Scaling, run it on the Monolith window. It works best from a steady 60 fps source.

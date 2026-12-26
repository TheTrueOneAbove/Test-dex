# Monolith

Your Android phone's desktop, in its own window on your PC. It replaces Samsung's discontinued DeX for PC app.

- **Desktop:** a separate Android desktop that resizes with the window, like a monitor. Your phone stays usable.
- **Mirror:** shows the phone's screen and turns the phone's display off to save battery.
- **Sound:** the phone's sound plays on your PC and is muted on the phone. Android 12 or newer works as is. On
  Android 11, unlock the phone before you start. Android 10 or older can't share sound, but video still works.
  Turn it off on the Desktop page, or mute it in the stream viewer. If sound is off, click once inside the window: browsers
  require a click before they play sound, and the window shows a prompt when it's waiting for one.
- **Phone:** shows your phone's specs once it connects.
- **Capture card:** show DeX through an HDMI capture card.
- **Saved:** each phone's settings load when it connects.
- **Frame gen:** set up and open Lossless Scaling.
- **Appearance:** pick a theme, accent color and app icon.
- **Logs:** what Monolith did and what went wrong.

## How it works

Monolith has its own streaming pipeline. There is no scrcpy window, SDL or ffmpeg on the PC.

```
phone: screen → hardware H.264 encoder → USB (adb)
PC:    stream.py → WebSocket → view.html → GPU video decoder (WebCodecs) → newest frame on screen
       mouse, touch, keyboard, scroll and window resizes travel back the same way
```

The phone side needs a small program to capture and encode the screen from inside Android. That is
**Monolith Server**: [scrcpy](https://github.com/Genymobile/scrcpy)'s open-source server (Apache-2.0), built from
source with Monolith's changes (`server/monolith-server.patch`):

- The Android desktop (DeX / desktop mode) asks Android 14+ to run at your stream's frame rate. Before, it followed the
  phone screen, which drops to 60 Hz while DeX is up.
- The encoder is told the real frame rate (stock: always 60), so 90/120 fps frames get the right size budget.

scrcpy's own server ships next to it as the fallback. If a phone won't run Monolith Server, Monolith switches to the
stock one by itself and remembers that phone until you restart it. **Logs** shows which server each stream uses.
Everything on the PC side is Monolith's.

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

1. Download **Monolith-Setup.exe** from the
   [latest release](https://github.com/TheTrueOneAbove/Test-dex/releases/latest) and run it. It installs for your
   Windows user only (no admin rights). It adds Monolith to the Start menu, and to the desktop if you tick the box.
   Remove it from Settings › Apps.
   Each time it starts, Monolith checks GitHub for a newer build. When one is out, it shows an **Update now** banner.
   That downloads the new installer, runs it and closes Monolith so the installer can replace it.
   Prefer not to install? **Monolith-win64.zip** runs from any folder.
2. On the phone, open Settings › About phone and tap **Build number** 7 times. Then turn on
   **Developer options › USB debugging**, plug the phone in and tap **Allow**.
3. Open Monolith. You don't need Python. `adb` and the phone-side server are included.

Monolith runs in its own windows, drawn by WebView2, the web engine built into Windows 10 and 11; no browser opens.
On a PC without WebView2 it falls back to an Edge or Chrome window.

**"Windows protected your PC"**: Monolith isn't signed with a paid code-signing certificate, so Windows warns about
anything downloaded that it hasn't seen many times. Click **More info › Run anyway** once. Monolith then removes the
"downloaded" mark from its own files, so it doesn't ask again (an installed Monolith never carries the mark; only the
installer you downloaded does).

## Logs

The **Logs** tab shows what Monolith did (phones connecting, streams starting and stopping, resyncs, errors, including
errors inside its own windows) and can copy them or open the folder (`%APPDATA%\Monolith\logs`, three files of at
most 1 MB each). Logging never slows a stream: a log line is only queued, a background thread writes it, and nothing is
logged per frame or per input event.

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
| Bottom edge | Back, Home, Recent apps, Notifications, mute, game mouse, gamepad, performance stats, full screen |

**Not yet:** copying from the phone to the PC clipboard.

Tests: `python -m unittest test_monolith`. Every push to `main` builds `Monolith-win64.zip` on GitHub Actions
and publishes it as the latest release.


## Games: mouse and gamepad

- **Game mouse** (mouse button in the bottom bar): the cursor is captured and the phone sees a real Android mouse
  (raw relative motion, buttons, wheel), which launchers like Zalith/Pojav need. Esc goes to the game (one tap per press,
  so Minecraft's menu works); to get the cursor back, **hold Esc for 5 seconds or press the Windows key**. Click to take it back.
  WASD and the rest of the keyboard work as before. In Desktop mode Android may attach a virtual mouse to the phone's own
  screen rather than the Desktop display; if the cursor doesn't reach the game there, use Mirror mode.
- **Gamepad**: plug in a PS5/Xbox pad and a gamepad button appears in the bar. It shows up on the phone as an Xbox 360-style pad.

## HDMI capture card (no streaming at all)

Open the **Capture card** tab. Phone USB-C → HDMI adapter → a USB capture card in the PC: the picture is displayed
untouched at the card's own frame rate, with nothing encoded on the phone. It needs a phone that outputs video over USB-C
and a capture card.

- **Resolution:** pick it in the viewer's top bar (4K 30 to 720p 120, whatever the card supports). Set DeX's external
  screen to the same resolution on the phone for the sharpest picture.
- **Uncompressed video:** the app asks the card (via the bundled ffmpeg) which modes it sends as NV12/YUY2 and lists
  them, marking MJPEG ones *compressed*; *Auto* picks the biggest uncompressed mode at 50+ fps (else 30+), and the bottom corner shows
  the format in use. A USB 2.0 card can't fit uncompressed 1080p 60 through the cable, so it gets MJPEG there; a USB 3
  card (blue port) gives uncompressed 1080p 60. The web version can't ask, so the browser picks.
- **Low delay:** each frame is drawn the moment the card delivers it (no video-player queue, only the newest frame kept),
  and mouse motion is sent every 4 ms instead of once per screen refresh.
- **Keyboard & mouse:** the viewer sends this PC's keyboard and mouse to the phone as a real HID keyboard and mouse, so
  DeX shows its own cursor and the phone's keyboard layout applies. Click the picture to hand over the mouse. Esc goes to
  the phone; hold Esc for 5 seconds or press the Windows key to get the mouse back (in a plain browser instead of the
  Monolith window, the browser's own hold-Esc of about 2 s applies). The Win key is not sent to the phone.
  Pick **Keyboard only** if the mouse is plugged into the phone's hub, or **Mouse only** if the keyboard is: the other
  device is then never created on the phone, so the one in the hub keeps working. Input is batched and merged on slow
  Wi-Fi (stale mouse motion is combined instead of replayed). It needs adb: a USB cable to the PC, or, with
  only the hub on the phone, wireless debugging: pair once in the Capture card tab (Developer options › Wireless debugging ›
  Pair device with pairing code), then connect.

### On a PC that can't run Monolith (school, work)

Open **https://thetrueoneabove.github.io/Test-dex/** in Chrome or Edge. It's the same capture-card viewer as a web page,
so nothing is downloaded or installed and Windows never shows "Windows protected your PC". Click **Start viewing**, then allow the camera when the
browser asks (the capture card counts as a camera). It shows the picture and plays the sound only: plug the keyboard and
mouse into the phone's USB hub. A managed PC can still block the camera, USB video devices or the site by policy; stick to
what your school or work allows.

## Frame generation (your own Lossless Scaling)

The **Frame gen** tab opens the Lossless Scaling you bought (found through Steam, or paste the path to
`LosslessScaling.exe`) and sets its frame generation from Monolith: pick a preset or edit the settings, then *Apply and open*.

| Preset | Mode | Flow scale | Performance mode | GPU cost |
| --- | --- | --- | --- | --- |
| Potato | Fixed 2× | 25% | on | minimal |
| Performance | Fixed 2× | 50% | on | very light |
| Balanced | Fixed 2× | 75% | off | light |
| Quality | Fixed 2× | 100% | off | medium |
| Jensen Huang | Fixed 4× | 100% | off | extreme |

Lossless Scaling has no API, so Monolith edits its `Settings.xml`: Lossless Scaling must be closed, a backup is made first
(*Restore previous settings* restores it), and only the values it recognises in the chosen profile are changed. If the file doesn't look
as expected, nothing is written and the message lists the elements it found. Monolith never bundles or touches `Lossless.dll`. Steam isn't needed: Monolith starts `LosslessScaling.exe` directly, and you can
paste its path if it's installed somewhere unusual.

The **Upscaler** setting picks Lossless Scaling's scaler: AMD FSR (runs on any GPU) or NVIDIA NIS, with a suggestion based on
your graphics card. DLSS isn't offered because it only works inside games built with it; no outside app can apply it.
It has not been run against a real Lossless Scaling install yet, only against a file shaped like the one it expects.

## Pixel and other phones without DeX

Desktop mode works on any Android 10+ phone: Monolith makes a second screen on the phone and shows it in a window.
On phones without DeX (Pixel, OnePlus, Motorola...), the Desktop tab offers **Turn on desktop mode**, which turns on
Android's own desktop windowing over USB (the developer settings *force desktop mode*, *freeform windows* and *resizable
activities*); restart the phone afterwards. No app has to be installed. It's most complete on Pixel 8 and newer with
Android 16; older Android versions give resizable windows with a simpler home screen.

## Themes

Appearance › *Theme* switches every Monolith window (panel, stream viewer, capture viewer) at once, live:

- **Graphite** (default): dark grey.
- **True black**: pure black, for OLED screens.
- **Glass**: frosted, see-through panels. While a stream is open, and when Windows asks for
  less transparency, it turns solid so the GPU goes to the stream.

The accent color picker works with all three. Text is Inter, bundled with the app (no internet needed). Motion is
short and calm, and Windows' *Animation effects* off (reduced motion) removes it entirely.

## App icon and desktop shortcut

Appearance › *App icon* has 10 designs: Blue, Midnight, Graphite, Aurora, Mint, Sunset, Crimson, Gold, Glass and DeX.
The choice is used inside Monolith, on its windows and on its desktop and Start menu shortcuts. The file
`Monolith.exe` itself always shows Blue (an exe's icon is fixed when it is built).

The first time `Monolith.exe` runs it adds itself to the desktop and Start menu. Appearance › *Shortcut on the
Windows desktop* adds or removes the desktop shortcut.

## Phone model on connect

Plugging in a Galaxy S21 or newer (S21/+/Ultra/FE through S25/+/Ultra/Edge/FE) plays a short 3D reveal of that phone, and the
Phone tab keeps it on show (drag to turn it). Pixel 6 to 10 (including a, Pro and Pro XL) get their own models; any other
phone gets a "Pear" phone in its own color.

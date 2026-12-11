# Monolith

Your Android phone's desktop, in a window on your PC. Monolith replaces Samsung's discontinued DeX for PC app.
It is built on [scrcpy](https://github.com/Genymobile/scrcpy).

- **Desktop:** a separate Android desktop that resizes with its window. Your phone stays usable.
- **Mirror:** shows your phone's screen and turns the phone's display off to save battery.
- **Device:** reads your phone's specs once when it connects: model, Android/One UI, chipset, RAM, storage,
  display and battery.
- **Appearance:** pick an accent color. Your choice is remembered.

## Install

1. Download **Monolith-win64.zip** from the
   [latest release](https://github.com/TheTrueOneAbove/Test-dex/releases/latest) and unzip it.
2. On the phone, turn on **Developer options**, then **USB debugging**, and plug the phone in.
3. Run **Monolith.exe**. You don't need Python or a separate scrcpy install; scrcpy and adb are included.

The control panel opens in your browser. Monolith quits on its own about a minute after you close that tab,
unless a phone is still streaming. If Windows SmartScreen warns about an unknown app, click
**More info › Run anyway**. The exe is unsigned.

### Run from source

Install Python 3 and scrcpy (`winget install --exact Genymobile.scrcpy`), then run `python monolith.py`
or double-click `Start Monolith.bat`.

### Build the exe

Every push to `main` builds `Monolith-win64.zip` on GitHub Actions (`.github/workflows/build.yml`)
and publishes it as the latest release.

## Performance

- Phones are detected the moment they connect (`adb track-devices`), with no polling.
- The page updates through one long-poll request that the server answers only when something changes.
- Specs are read once per connection, in a single adb call.
- The stream uses H.265 at 16 Mbps with hardware decoding. Switch to H.264 if a phone won't start.

The panel only listens on `127.0.0.1` and rejects requests from other sites.

Tests: `python -m unittest test_monolith`

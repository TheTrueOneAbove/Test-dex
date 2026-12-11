# Monolith

Your Android phone's desktop, in a window on your PC. Monolith replaces Samsung's discontinued DeX for PC app.
It is built on [scrcpy](https://github.com/Genymobile/scrcpy).

- **Desktop:** a separate Android desktop that resizes with its window. Your phone stays usable.
- **Mirror:** shows your phone's screen and turns the phone's display off to save battery.
- **Device:** reads your phone's specs once when it connects: model, Android/One UI, chipset, RAM, storage,
  display and battery.
- **Appearance:** pick an accent color. Your choice is remembered.

## Setup (once)

1. Install [Python 3](https://www.python.org/downloads/). No pip packages are needed.
2. Install scrcpy v3 or later (it includes adb):
   `winget install --exact Genymobile.scrcpy`.
   You can also unzip the official release into this folder.
3. On the phone, turn on **Developer options**, then **USB debugging**, and plug the phone in.

## Run

Double-click `Start Monolith.bat` (or run `python monolith.py`). The control panel opens in your browser.

## Performance

- Phones are detected the moment they connect (`adb track-devices`), with no polling.
- The page updates through one long-poll request that the server answers only when something changes.
- Specs are read once per connection, in a single adb call.
- The stream uses H.265 at 16 Mbps with hardware decoding. Switch to H.264 if a phone won't start.

The panel only listens on `127.0.0.1` and rejects requests from other sites.

Tests: `python -m unittest test_monolith`

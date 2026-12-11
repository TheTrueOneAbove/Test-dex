# DeX for PC

Run your Android phone's desktop mode in a resizable window on your PC, or mirror the phone screen.
This replaces Samsung's discontinued DeX for PC app. It is built on [scrcpy](https://github.com/Genymobile/scrcpy).

## Setup (once)

1. Install [Python 3](https://www.python.org/downloads/). No pip packages are needed.
2. Install scrcpy v3 or later (it includes adb):
   `winget install --exact Genymobile.scrcpy`.
   You can also unzip the official release into this folder.
3. On the phone, turn on **Developer options**, then **USB debugging**, and plug the phone in with USB.

## Run

Double-click `Start DeX.bat` (or run `python dex.py`). A control panel opens in your browser.
Pick your phone, choose **Desktop** or **Mirror phone**, and press **Start**.

- **Desktop** creates a separate Android display at desktop density. It resizes with the window, and
  your phone stays usable. If the desktop opens empty, enter a launcher package in **Start app**.
- **Mirror phone** shows the phone's own screen and turns the phone's display off to save battery.
- If it won't start, switch the codec to **H.264** or lower the resolution.

Defaults: H.265, 16 Mbps, 60 fps, hardware decoding. The panel only listens on `127.0.0.1`.

Tests: `python -m unittest test_dex`

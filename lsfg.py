"""Launch Lossless Scaling (the copy you bought) and set its frame-generation options from Monolith.

Lossless Scaling has no API: its settings live in %LOCALAPPDATA%\\Lossless Scaling\\Settings.xml and it rewrites that file
when it exits. So applying a preset means: LS must be closed, the file is backed up, only the values we recognise inside one
profile are edited in place (everything else stays byte for byte), and the result is re-parsed. If the file does not look the
way we expect, nothing is written and the error lists the element names found, so a mismatch is visible instead of silent."""
import json
import os
import re
import subprocess
import sys
import time
import xml.etree.ElementTree as ET
from pathlib import Path

STEAM_APP_ID = 993090
EXE_NAME = "LosslessScaling.exe"
WINDOWS = sys.platform == "win32"
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

# What each preset sets. flow = "Flow scale" %: how sharp the motion estimate is (more = better picture, heavier on the GPU).
FIELDS = ("mode", "multiplier", "target", "flow", "perf", "capture", "scaling")
PRESETS = {  # ordered from least to most demanding
    "potato": dict(label="Potato", cost="Minimal", mode="FIXED", multiplier=2, target=60, flow=25, perf=True, capture="DXGI", scaling="OFF",
                   note="Cheapest possible: lighter model, quarter motion detail. For weak or integrated GPUs."),
    "performance": dict(label="Performance", cost="Very light", mode="FIXED", multiplier=2, target=60, flow=50, perf=True, capture="DXGI", scaling="OFF",
                        note="2x with the lighter model and half motion detail. Small artifacts, big saving."),
    "balanced": dict(label="Balanced", cost="Light", mode="FIXED", multiplier=2, target=60, flow=75, perf=False, capture="WGC", scaling="OFF",
                     note="2x with slightly reduced motion detail. The one to leave on."),
    "quality": dict(label="Quality", cost="Medium", mode="FIXED", multiplier=2, target=60, flow=100, perf=False, capture="WGC", scaling="OFF",
                    note="2x at full motion detail. Cleanest picture; keep your GPU under ~90% busy."),
    "jensen": dict(label="Jensen Huang", cost="Extreme", mode="FIXED", multiplier=4, target=60, flow=100, perf=False, capture="WGC", scaling="OFF",
                   note="4x: three of every four frames are generated. Full detail, heaviest model. Needs a big GPU and "
                        "a steady base frame rate; the more you buy, the more you save."),
}
MODES = ("FIXED", "ADAPTIVE")
# Upscalers Lossless Scaling offers. FSR = AMD FidelityFX (any GPU), NIS = NVIDIA Image Scaling. DLSS is not here on purpose:
# it only works inside games built with it, so no outside program (Lossless Scaling included) can apply it.
SCALERS = ("OFF", "LS1", "FSR", "NIS", "SGSR")
KNOWN_SCALING = {"off", "none", "ls1", "fsr", "nis", "sgsr", "integer", "nearestneighbor", "xbr", "bcas", "anime4k", "sharpbilinear", "bicubic"}
CAPTURES = ("DXGI", "WGC")


def clean(v):
    """Validated values for FIELDS (raises ValueError): the preset or custom settings coming from the page."""
    mode = str(v.get("mode", "FIXED")).upper()
    cap = str(v.get("capture", "DXGI")).upper()
    scaling = str(v.get("scaling", "OFF")).upper()
    if mode not in MODES or cap not in CAPTURES or scaling not in SCALERS:
        raise ValueError("Unknown mode or capture method.")
    mult, target, flow = int(v.get("multiplier", 2)), int(v.get("target", 60)), int(v.get("flow", 100))
    if not (2 <= mult <= 20 and 10 <= target <= 480 and 10 <= flow <= 100):
        raise ValueError("A setting is out of range.")
    return {"mode": mode, "multiplier": mult, "target": target, "flow": flow, "perf": bool(v.get("perf")), "capture": cap, "scaling": scaling}


# ---- where things are -----------------------------------------------------------------------------------------------
def config_file():
    base = os.environ.get("APPDATA") or str(Path.home() / ".config")
    return Path(base) / "Monolith" / "lsfg.json"


def load_config():
    try:
        return json.loads(config_file().read_text())
    except (OSError, ValueError):
        return {}


def save_config(cfg):
    f = config_file()
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps(cfg))


def settings_path():
    base = os.environ.get("LOCALAPPDATA")
    return Path(base) / "Lossless Scaling" / "Settings.xml" if base else None


def steam_libraries():
    roots = []
    if WINDOWS:
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam") as k:
                roots.append(Path(winreg.QueryValueEx(k, "SteamPath")[0]))
        except OSError:
            pass
        roots += [Path(os.environ.get(e, "C:\\Program Files (x86)")) / "Steam" for e in ("ProgramFiles(x86)", "ProgramFiles")]
    libs = list(roots)
    for r in roots:
        try:
            libs += [Path(p.replace("\\\\", "\\")) for p in re.findall(r'"path"\s+"([^"]+)"', (r / "steamapps" / "libraryfolders.vdf").read_text(errors="ignore"))]
        except OSError:
            pass
    return libs


def find_exe(custom=None):
    """Your saved path first, then Steam libraries, then the usual places a copy without Steam ends up."""
    if custom and valid_exe(custom):
        return Path(custom)
    places = [lib / "steamapps" / "common" / "Lossless Scaling" for lib in steam_libraries()]
    places += [Path(os.environ[e]) / sub for e in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA") if os.environ.get(e)
               for sub in ("Lossless Scaling", "Programs\\Lossless Scaling")]
    for d in places:
        if (d / EXE_NAME).is_file():
            return d / EXE_NAME
    return None


def has_steam():
    return WINDOWS and any((r / "steam.exe").is_file() for r in steam_libraries())


def valid_exe(path):
    """Only the real program can be chosen: a web page must never be able to make Monolith run an arbitrary file."""
    p = Path(path)
    return p.is_file() and p.name.lower() == EXE_NAME.lower()


def is_running():
    if not WINDOWS:
        return False
    out = subprocess.run(["tasklist", "/FI", f"IMAGENAME eq {EXE_NAME}", "/NH"], capture_output=True, text=True,
                         creationflags=NO_WINDOW).stdout
    return EXE_NAME.lower() in out.lower()


def launch(exe=None):
    """Start it directly from its exe (no Steam needed). Only if we can't find it and Steam is there, ask Steam."""
    if exe:
        subprocess.Popen([str(exe)], cwd=str(Path(exe).parent), creationflags=NO_WINDOW)
    elif has_steam():
        os.startfile(f"steam://rungameid/{STEAM_APP_ID}")
    elif WINDOWS:
        raise RuntimeError(f"Couldn't find Lossless Scaling. Paste the path to {EXE_NAME} above.")
    else:
        raise RuntimeError("Lossless Scaling is a Windows program.")


_gpus = None


def gpus():
    """Graphics card names, read once (to suggest FSR on AMD, NIS on NVIDIA)."""
    global _gpus
    if _gpus is None:
        _gpus = []
        if WINDOWS:
            try:
                out = subprocess.run(["powershell", "-NoProfile", "-Command", "(Get-CimInstance Win32_VideoController).Name"],
                                     capture_output=True, text=True, timeout=15, creationflags=NO_WINDOW).stdout
                _gpus = [l.strip() for l in out.splitlines() if l.strip()]
            except (OSError, subprocess.TimeoutExpired):
                pass
    return _gpus


def suggested_scaler(names):
    joined = " ".join(names).lower()
    return "NIS" if "nvidia" in joined or "geforce" in joined or "rtx" in joined else "FSR" if any(
        k in joined for k in ("amd", "radeon")) else "FSR"   # FSR runs on any GPU, Intel included


# ---- Settings.xml ---------------------------------------------------------------------------------------------------
def _profiles(root):
    holder = next((e for e in root.iter() if e.tag.lower().endswith("profiles")), None)
    return list(holder) if holder is not None else []


def _title(p):
    for c in p:
        if c.tag.lower() in ("title", "name", "profilename") and (c.text or "").strip():
            return c.text.strip()
    return ""


def list_profiles(path):
    root = ET.fromstring(Path(path).read_bytes().decode("utf-8-sig"))
    return [{"i": i, "title": _title(p) or f"Profile {i + 1}"} for i, p in enumerate(_profiles(root))]


def _find(profile, names, contains=()):
    """The child element for a setting: an exact name first, else an LSFG* element whose name contains a keyword."""
    by_lower = {c.tag.lower(): c for c in profile}
    for n in names:
        if n.lower() in by_lower:
            return by_lower[n.lower()]
    for c in profile:
        t = c.tag.lower()
        if t.startswith("lsfg") and any(k in t for k in contains):
            return c
    return None


def _case(old, new):
    return new.upper() if old.isupper() else new.lower() if old.islower() else new.capitalize()


def plan_changes(profile, v):
    """-> (changes [(tag, old, new)], missing field names). Values are only written in the form the file already uses."""
    changes, missing = [], []
    for field, names, words in (("mode", ("LSFG3Mode1", "LSFG3Mode"), ("mode",)), ("multiplier", ("LSFG3Multiplier",), ("multiplier",)),
                                ("flow", ("LSFGFlowScale",), ("flow",)), ("target", (), ("target",)),
                                ("perf", (), ("perform", "size")), ("capture", ("CaptureApi",), ()), ("scaling", ("ScalingType",), ())):
        el = _find(profile, names, words)
        old = (el.text or "").strip() if el is not None else None
        new = None
        if old is not None:
            if field == "mode" and old.upper() in MODES:
                new = _case(old, v["mode"])
            elif field == "multiplier" and old.isdigit():
                new = str(v["multiplier"])
            elif field == "target" and old.isdigit():
                new = str(v["target"])
            elif field == "flow" and re.fullmatch(r"\d+(\.\d+)?", old):
                new = str(v["flow"] / 100) if float(old) <= 1.0 else str(v["flow"])   # a fraction or a percent, as the file has it
            elif field == "perf" and old.lower() in ("true", "false"):
                new = _case(old, str(v["perf"]).lower()) if old.lower() == old else str(v["perf"])
            elif field == "capture" and old.upper() in CAPTURES:
                new = _case(old, v["capture"])
            elif field == "scaling" and old.lower() in KNOWN_SCALING:
                want = v["scaling"]
                # LS1/FSR/NIS are written as acronyms; "off" keeps the file's own spelling if it has one (guessed "Off" otherwise)
                new = (old if old.lower() in ("off", "none") else "Off") if want == "OFF" else want
        if new is None:
            missing.append(field)
        elif new != old:
            changes.append((el.tag, old, new))
    return changes, missing


def _spans(text, tag_names):
    """Character ranges of each profile element in the raw text, in document order."""
    return [m.span() for m in re.finditer(rf"<({'|'.join(map(re.escape, tag_names))})(?=[\s>/])[^>]*?(?:/>|>.*?</\1>)", text, re.S)]


def apply(path, v, profile=0, keep=5):
    """Write `v` (from clean()) into one profile of Settings.xml. Returns a list of 'Element: old -> new' strings."""
    if is_running():
        raise RuntimeError("Close Lossless Scaling first: it rewrites its settings when it exits and would undo this.")
    path = Path(path)
    raw = path.read_bytes()
    bom = b"\xef\xbb\xbf" if raw.startswith(b"\xef\xbb\xbf") else b""
    text = raw[len(bom):].decode("utf-8")
    try:
        root = ET.fromstring(text)
    except ET.ParseError as e:
        raise RuntimeError(f"Settings.xml can't be read ({e}). Nothing was changed.")
    profiles = _profiles(root)
    if not 0 <= profile < len(profiles):
        raise RuntimeError("That profile doesn't exist in Settings.xml.")
    prof = profiles[profile]
    changes, missing = plan_changes(prof, v)
    required = {"mode", "multiplier", "flow"} & set(missing)
    if required:
        raise RuntimeError("This Lossless Scaling version stores its settings differently than expected, so nothing was changed. "
                           f"Missing: {', '.join(sorted(required))}. Elements in this profile: {', '.join(c.tag for c in prof)}.")
    spans = _spans(text, {p.tag for p in profiles})
    if len(spans) != len(profiles):
        raise RuntimeError("Couldn't locate that profile in the file safely. Nothing was changed.")
    a, b = spans[profile]
    block = text[a:b]
    for tag, old, new in changes:
        block, n = re.subn(rf"(<{re.escape(tag)}>\s*){re.escape(old)}(\s*</{re.escape(tag)}>)", lambda m: m.group(1) + new + m.group(2), block, count=1)
        if n != 1:
            raise RuntimeError(f"Couldn't edit {tag} safely. Nothing was changed.")
    new_raw = bom + (text[:a] + block + text[b:]).encode("utf-8")
    ET.fromstring(new_raw.decode("utf-8-sig"))  # must still parse
    backup = path.with_name(f"Settings.xml.monolith-{time.strftime('%Y%m%d-%H%M%S')}.bak")
    backup.write_bytes(raw)
    tmp = path.with_name("Settings.xml.monolith-tmp")
    tmp.write_bytes(new_raw)
    os.replace(tmp, path)
    for old_backup in sorted(path.parent.glob("Settings.xml.monolith-*.bak"))[:-keep]:
        old_backup.unlink(missing_ok=True)
    out = [f"{tag}: {old} → {new}" for tag, old, new in changes] or ["Already set"]
    return out + [f"Not found in this version, set by hand: {', '.join(missing)}"] * bool(missing)


def restore(path):
    """Put the newest Monolith backup back (LS must be closed)."""
    if is_running():
        raise RuntimeError("Close Lossless Scaling first.")
    backups = sorted(Path(path).parent.glob("Settings.xml.monolith-*.bak"))
    if not backups:
        raise RuntimeError("There's no backup yet.")
    os.replace(backups[-1], path)
    return backups[-1].name


def status():
    cfg = load_config()
    exe = find_exe(cfg.get("exe"))
    sp = settings_path()
    g = gpus()
    info = {"presets": PRESETS, "exe": str(exe) if exe else "", "windows": WINDOWS, "running": is_running(), "steam": has_steam(),
            "gpus": g, "scaler": suggested_scaler(g), "custom": cfg.get("exe", ""),
            "settings": bool(sp and sp.is_file()), "profiles": [], "error": ""}
    if info["settings"]:
        try:
            info["profiles"] = list_profiles(sp)
        except (OSError, ET.ParseError) as e:
            info["error"] = f"Settings.xml can't be read: {e}"
    return info

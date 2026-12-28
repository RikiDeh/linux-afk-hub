#!/usr/bin/env python3
"""Core helpers for Linux AFK Game Studio: config, logging, X11 display probing."""
import copy
import json
import logging
import os
import re
import time
from logging.handlers import RotatingFileHandler

CONFIG_DIR = os.path.expanduser("~/.config/afk-hub")
MACROS_DIR = os.path.join(CONFIG_DIR, "macros")
CONFIG_FILE = os.path.join(CONFIG_DIR, "config.json")
LOG_FILE = os.path.join(CONFIG_DIR, "afk-hub.log")
DISPLAY_IPC_FILE = os.path.join(
    "/tmp", f"afk_gamescope_display_{os.getuid()}.txt"
)
SINGLE_INSTANCE_FILE = os.path.join("/tmp", f"afk-hub-{os.getuid()}.lock")

DEFAULT_CONFIG = {
    "games": [
        {"name": "Roblox (Sober)", "cmd": "flatpak run org.vinegarhq.Sober", "grab": True},
        {"name": "Minecraft Bedrock", "cmd": "flatpak run io.mrarm.mcpelauncher", "grab": True},
        {"name": "Dawn Launcher", "cmd": "flatpak run gg.dawn.Launcher", "grab": False},
    ],
    "selected_game": 0,
    "resolution": "960x540",
    "fps": 15,
    "grab": True,
    "active_macro": "default.rec",
    "speed": "1x",
    "continuous_loop": True,
    "max_idle_gap_ms": 0,
    "optimize_min_mode": True,
    "afk_optimizer": {
        "enabled": True,
        "sober_config": True,
        "sober_settings": True,
        "power_profile": True,
        "restore_on_exit": True,
    },
    "clicker": {
        "interval_ms": 100,
        "button": "Left",
        "click_type": "Single Click",
        "location": "Current Cursor Position",
        "x": 0,
        "y": 0,
    },
}

RESOLUTIONS = ["800x450", "960x540", "1280x720", "1600x900", "1920x1080"]
FPS_CHOICES = ["10", "15", "20", "30", "60"]
SPEEDS = ["0.5x", "1x", "1.5x", "2x", "4x"]
CLICK_BUTTONS = ["Left", "Right", "Middle"]
CLICK_TYPES = ["Single Click", "Double Click"]
CLICK_LOCATIONS = ["Current Cursor Position", "Fixed Coordinates (X, Y)"]


def deep_merge(base, override):
    """Recursively merge override into a copy of base; unknown keys survive."""
    if not isinstance(base, dict) or not isinstance(override, dict):
        return copy.deepcopy(override)
    result = copy.deepcopy(base)
    for key, value in override.items():
        if key in result and isinstance(result[key], dict) and isinstance(value, dict):
            result[key] = deep_merge(result[key], value)
        else:
            result[key] = copy.deepcopy(value)
    return result


def sanitize_config(raw):
    """Return a config dict that is guaranteed to match the expected schema."""
    cfg = deep_merge(DEFAULT_CONFIG, raw if isinstance(raw, dict) else {})
    if not isinstance(cfg.get("games"), list):
        cfg["games"] = copy.deepcopy(DEFAULT_CONFIG["games"])
    games = []
    for g in cfg["games"]:
        if isinstance(g, dict) and "name" in g:
            cmd = g.get("cmd", g.get("command"))
            if not cmd:
                continue
            grab = g.get("grab", g.get("needs_grab", True))
            games.append({"name": str(g["name"]), "cmd": str(cmd), "grab": bool(grab)})
    cfg["games"] = games or copy.deepcopy(DEFAULT_CONFIG["games"])
    try:
        sel = cfg.get("selected_game", cfg.get("selected_game_idx", 0))
        cfg["selected_game"] = max(0, min(int(sel), len(cfg["games"])))
    except (TypeError, ValueError):
        cfg["selected_game"] = 0
    if cfg.get("resolution") not in RESOLUTIONS:
        cfg["resolution"] = DEFAULT_CONFIG["resolution"]
    try:
        fps = int(cfg.get("fps", 15))
    except (TypeError, ValueError):
        fps = 15
    cfg["fps"] = fps if str(fps) in FPS_CHOICES else 15
    if cfg.get("speed") not in SPEEDS:
        cfg["speed"] = "1x"
    cfg["continuous_loop"] = bool(cfg.get("continuous_loop", True))
    cfg["grab"] = bool(cfg.get("grab", True))
    cfg["optimize_min_mode"] = bool(cfg.get("optimize_min_mode", True))
    opt = cfg.get("afk_optimizer")
    if not isinstance(opt, dict):
        opt = copy.deepcopy(DEFAULT_CONFIG["afk_optimizer"])
    cfg["afk_optimizer"] = {
        "enabled": bool(opt.get("enabled", True)),
        "sober_config": bool(opt.get("sober_config", True)),
        "sober_settings": bool(opt.get("sober_settings", True)),
        "power_profile": bool(opt.get("power_profile", True)),
        "restore_on_exit": bool(opt.get("restore_on_exit", True)),
    }
    try:
        cfg["max_idle_gap_ms"] = max(0, int(cfg.get("max_idle_gap_ms", 0)))
    except (TypeError, ValueError):
        cfg["max_idle_gap_ms"] = 0
    clicker = cfg.get("clicker")
    if not isinstance(clicker, dict):
        clicker = copy.deepcopy(DEFAULT_CONFIG["clicker"])
    cfg["clicker"] = clicker
    try:
        clicker["interval_ms"] = max(1, min(60000, int(clicker.get("interval_ms", 100))))
    except (TypeError, ValueError):
        clicker["interval_ms"] = 100
    if clicker.get("button") not in CLICK_BUTTONS:
        clicker["button"] = "Left"
    if clicker.get("click_type") not in CLICK_TYPES:
        clicker["click_type"] = "Single Click"
    if clicker.get("location") not in CLICK_LOCATIONS:
        clicker["location"] = "Current Cursor Position"
    for axis, limit in (("x", 3840), ("y", 2160)):
        try:
            clicker[axis] = max(0, min(limit, int(clicker.get(axis, 0))))
        except (TypeError, ValueError):
            clicker[axis] = 0
    return cfg


def load_config():
    raw = {}
    if os.path.exists(CONFIG_FILE):
        try:
            with open(CONFIG_FILE, "r", encoding="utf-8") as f:
                raw = json.load(f)
        except Exception:
            logging.getLogger("afk-hub").exception("Gagal membaca %s, memakai default", CONFIG_FILE)
            raw = {}
    return sanitize_config(raw)


def save_config(config):
    try:
        os.makedirs(CONFIG_DIR, exist_ok=True)
        tmp = CONFIG_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(config, f, indent=2)
        os.replace(tmp, CONFIG_FILE)
        return True
    except Exception:
        logging.getLogger("afk-hub").exception("Gagal menyimpan config")
        return False


def setup_logging():
    os.makedirs(CONFIG_DIR, exist_ok=True)
    logger = logging.getLogger()
    logger.setLevel(logging.INFO)
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
    fh = RotatingFileHandler(LOG_FILE, maxBytes=512 * 1024, backupCount=2)
    fh.setFormatter(fmt)
    logger.addHandler(fh)
    sh = logging.StreamHandler()
    sh.setFormatter(fmt)
    logger.addHandler(sh)
    return logger


def read_display_ipc():
    """Return the DISPLAY recorded by the running gamescope wrapper, or None."""
    try:
        with open(DISPLAY_IPC_FILE, "r", encoding="utf-8") as f:
            value = f.read().strip()
    except OSError:
        return None
    return validate_display(value)


def write_display_ipc(display):
    try:
        with open(DISPLAY_IPC_FILE, "w", encoding="utf-8") as f:
            f.write(display or "")
    except OSError:
        pass


def clear_display_ipc():
    try:
        os.unlink(DISPLAY_IPC_FILE)
    except OSError:
        pass


def validate_display(value):
    """Accept ':N' or ':N.M' and only return it if the X socket exists."""
    if not value:
        return None
    value = value.strip()
    m = re.match(r"^:(\d+)(?:\.(\d+))?$", value)
    if not m:
        return None
    num = m.group(1)
    sock = f"/tmp/.X11-unix/X{num}"
    if os.path.exists(sock):
        return value
    return None


def resolve_target_display(fallback=None):
    """Best display to send automation input to: gamescope > env DISPLAY > fallback."""
    for candidate in (read_display_ipc(), os.environ.get("DISPLAY"), fallback):
        d = validate_display(candidate)
        if d:
            return d
    return os.environ.get("DISPLAY") or fallback or ":0"


def acquire_single_instance():
    """Return an open lock file handle, or None if another instance is running."""
    import fcntl

    fh = open(SINGLE_INSTANCE_FILE, "a+")
    try:
        fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        fh.close()
        return None
    fh.seek(0)
    fh.truncate()
    fh.write(str(os.getpid()))
    fh.flush()
    return fh


def format_duration(seconds):
    seconds = max(0, int(seconds))
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    return f"{h:02d}:{m:02d}:{s:02d}"


def now_str():
    return time.strftime("%H:%M:%S")

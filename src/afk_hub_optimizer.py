#!/usr/bin/env python3
"""AFK Optimizer: apply/restore low-power settings for Sober (Roblox) and the system.

Targets:
  * Sober config.json: graphics_optimization_mode -> "performance", disable discord RPC/gamemode
  * Sober GlobalBasicSettings_13.xml: GraphicsQualityLevel, SavedQualityLevel, FramerateCap
  * Sober fflags whitelist: DFIntDebugFRMQualityLevelOverride=0, texture quality 0
  * System power profile: powerprofilesctl set power-saver (via polkit, no root password needed)
  * Optional gamescope flags: --framerate-limit, no --force-composition, --rt if permitted

Every change is backed up first (see latest_backup) and restored by restore_sober_config() /
restore_sober_settings().
"""
import json
import os
import re
import shutil
import subprocess
import time

SOBER_APP_ID = "org.vinegarhq.Sober"
SOBER_CONFIG_DIR = os.path.expanduser(f"~/.var/app/{SOBER_APP_ID}/config/sober")
SOBER_CONFIG_FILE = os.path.join(SOBER_CONFIG_DIR, "config.json")
SOBER_SETTINGS_FILE = os.path.expanduser(
    f"~/.var/app/{SOBER_APP_ID}/data/sober/appData/GlobalBasicSettings_13.xml"
)
BACKUP_DIR = os.path.expanduser("~/.config/afk-hub/backups")

LOW_QUALITY = {
    "GraphicsQualityLevel": "1",
    "SavedQualityLevel": "1",
    "FramerateCap": "10",
    "MaxQualityEnabled": "false",
}

SOBER_FFLAGS = {
    "DFIntDebugFRMQualityLevelOverride": 0,
    "DFFlagTextureQualityOverrideEnabled": True,
    "DFIntTextureQualityOverride": 0,
}

# FFlag yang salah tempat / tidak di-whitelist
OBSOLETE_FFLAGS = ["DFIntTaskSchedulerTargetFps", "FFlagExample"]


def _backup_path(path):
    rel = os.path.relpath(path, os.path.expanduser("~"))
    safe = rel.replace(os.sep, "__")
    stamp = time.time_ns() // 1_000_000  # ms, zero-padded so sorting is chronological
    return os.path.join(BACKUP_DIR, f"{safe}.{stamp:018d}.bak")


_session_backups = {}


def backup_file(path):
    """Backup the file once per process before the first modification; returns the backup path."""
    if not os.path.exists(path):
        return None
    existing = _session_backups.get(path)
    if existing and os.path.exists(existing):
        return existing
    os.makedirs(BACKUP_DIR, exist_ok=True)
    backup = _backup_path(path)
    shutil.copy2(path, backup)
    _session_backups[path] = backup
    return backup


def clear_session_backups():
    """Forget in-memory backup tracking (called after restore)."""
    _session_backups.clear()


def latest_backup(path):
    rel = os.path.relpath(path, os.path.expanduser("~"))
    safe = rel.replace(os.sep, "__")
    try:
        files = sorted(
            f for f in os.listdir(BACKUP_DIR) if f.startswith(safe + ".") and f.endswith(".bak")
        )
    except FileNotFoundError:
        return None
    if not files:
        return None
    return os.path.join(BACKUP_DIR, files[-1])


def _load_sober_config():
    if not os.path.exists(SOBER_CONFIG_FILE):
        return None
    with open(SOBER_CONFIG_FILE, "r", encoding="utf-8") as f:
        text = f.read()
    # Sober config has // comment header lines before the JSON
    idx = text.find("{")
    if idx < 0:
        raise ValueError("config.json Sober tidak berisi JSON")
    return json.loads(text[idx:])


def _load_sober_config_header():
    """Return the leading // comment header Sober writes, so it is preserved on save."""
    try:
        with open(SOBER_CONFIG_FILE, "r", encoding="utf-8") as f:
            lines = []
            for line in f:
                if line.lstrip().startswith("//"):
                    lines.append(line)
                else:
                    break
            return "".join(lines)
    except OSError:
        return ""


def _save_sober_config(cfg, header=""):
    with open(SOBER_CONFIG_FILE, "w", encoding="utf-8") as f:
        if header:
            f.write(header)
        json.dump(cfg, f, indent=4)
        f.write("\n")


def apply_sober_config():
    """Set Sober config to low-power mode. Returns list of change descriptions."""
    changes = []
    if not os.path.exists(SOBER_CONFIG_FILE):
        return ["Sober config tidak ditemukan"]
    backup_file(SOBER_CONFIG_FILE)
    header = _load_sober_config_header()
    cfg = _load_sober_config()
    if cfg.get("graphics_optimization_mode") != "performance":
        changes.append(f"graphics_optimization_mode: {cfg.get('graphics_optimization_mode')} -> performance")
        cfg["graphics_optimization_mode"] = "performance"
    for key in ("discord_rpc_enabled", "enable_gamemode", "enable_hidpi", "server_location_indicator_enabled"):
        if cfg.get(key):
            cfg[key] = False
            changes.append(f"{key} -> false")
    fflags = cfg.get("fflags")
    if not isinstance(fflags, dict):
        fflags = {}
        cfg["fflags"] = fflags
    for key in OBSOLETE_FFLAGS:
        if key in fflags:
            del fflags[key]
            changes.append(f"fflags hapus: {key}")
    for key, value in SOBER_FFLAGS.items():
        if fflags.get(key) != value:
            fflags[key] = value
            changes.append(f"fflags: {key} = {value}")
    if changes:
        _save_sober_config(cfg, header)
    return changes


def restore_sober_config():
    backup = _session_backups.get(SOBER_CONFIG_FILE) or latest_backup(SOBER_CONFIG_FILE)
    if not backup or not os.path.exists(backup):
        return ["Tidak ada backup Sober config"]
    shutil.copy2(backup, SOBER_CONFIG_FILE)
    _session_backups.pop(SOBER_CONFIG_FILE, None)
    return [f"Sober config dipulihkan dari {os.path.basename(backup)}"]


def _xml_replace_item(text, name, value):
    pattern = re.compile(r'(<[^>]*\bname="%s"[^>]*>)([^<]*)(</[^>]*>)' % re.escape(name))
    if pattern.search(text):
        return pattern.sub(lambda m: m.group(1) + value + m.group(3), text, count=1)
    return text


def _xml_get_item(text, name):
    m = re.search(r'<[^>]*\bname="%s"[^>]*>([^<]*)<' % re.escape(name), text)
    return m.group(1) if m else None


def apply_sober_settings():
    """Lower Roblox in-engine graphics quality + frame cap in GlobalBasicSettings_13.xml."""
    changes = []
    if not os.path.exists(SOBER_SETTINGS_FILE):
        return ["GlobalBasicSettings_13.xml tidak ditemukan (jalankan Sober sekali dulu)"]
    backup_file(SOBER_SETTINGS_FILE)
    with open(SOBER_SETTINGS_FILE, "r", encoding="utf-8") as f:
        text = f.read()
    for name, value in LOW_QUALITY.items():
        current = _xml_get_item(text, name)
        if current is None:
            # tag does not exist: skip (Roblox will add it on next save)
            continue
        if current != value:
            changes.append(f"{name}: {current} -> {value}")
            text = _xml_replace_item(text, name, value)
    if changes:
        with open(SOBER_SETTINGS_FILE, "w", encoding="utf-8") as f:
            f.write(text)
    return changes


def restore_sober_settings():
    backup = _session_backups.get(SOBER_SETTINGS_FILE) or latest_backup(SOBER_SETTINGS_FILE)
    if not backup or not os.path.exists(backup):
        return ["Tidak ada backup GlobalBasicSettings"]
    shutil.copy2(backup, SOBER_SETTINGS_FILE)
    _session_backups.pop(SOBER_SETTINGS_FILE, None)
    return [f"GlobalBasicSettings dipulihkan dari {os.path.basename(backup)}"]


def get_power_profile():
    try:
        out = subprocess.run(
            ["powerprofilesctl", "get"], capture_output=True, text=True, timeout=3
        )
        return out.stdout.strip() or None
    except Exception:
        return None


def set_power_profile(profile):
    """profile in balanced / power-saver / performance. Works without root via polkit."""
    try:
        out = subprocess.run(
            ["powerprofilesctl", "set", profile], capture_output=True, text=True, timeout=5
        )
        if out.returncode != 0:
            return f"gagal: {out.stderr.strip() or out.stdout.strip()}"
        return f"power profile -> {profile}"
    except FileNotFoundError:
        return "powerprofilesctl tidak terpasang"
    except Exception as e:
        return f"gagal: {e}"


def build_gamescope_cmd(cmd, resolution, fps, grab, ipc_file, optimize=True):
    """Return the gamescope command list. Optimized mode avoids forced composition and
    adds a framerate limit, while still pinning the output refresh."""
    w, h = map(int, resolution.split("x"))
    args = ["gamescope", "-W", str(w), "-H", str(h), "-r", str(fps)]
    if optimize:
        args += ["--framerate-limit", str(fps)]
    else:
        args += ["--force-composition"]
    if grab:
        args.append("--force-grab-cursor")
    wrapped = f'echo "$DISPLAY" > {ipc_file!r}; exec {cmd}'
    return args + ["--", "bash", "-c", wrapped]

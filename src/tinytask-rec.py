#!/usr/bin/env python3
"""Record keyboard/mouse events from evdev into a .rec macro file.

Usage: tinytask-rec <output_file> [--exclude F8,F9,F10]
Exit code 2 when no readable input devices are found (e.g. user not in `input` group).
"""
import os
import select
import signal
import sys
import time

try:
    import evdev
except ImportError:
    print("Error: python-evdev tidak terpasang (paket: python-evdev / python3-evdev).", file=sys.stderr)
    sys.exit(2)

USAGE = "Usage: tinytask-rec <output_file> [--exclude F8,F9,F10]"

if len(sys.argv) < 2:
    print(USAGE, file=sys.stderr)
    sys.exit(1)

out_file = sys.argv[1]
exclude_names = set()
if "--exclude" in sys.argv:
    idx = sys.argv.index("--exclude")
    if idx + 1 < len(sys.argv):
        exclude_names = {n.strip().upper() for n in sys.argv[idx + 1].split(",") if n.strip()}

exclude_codes = {
    getattr(evdev.ecodes, f"KEY_{name}")
    for name in (exclude_names or {"F8", "F9", "F10"})
    if hasattr(evdev.ecodes, f"KEY_{name}")
}

# Ambil keyboard dan mouse fisik dari evdev
devs = []
for p in evdev.list_devices():
    try:
        d = evdev.InputDevice(p)
        name = d.name.lower()
        if "ydotool" in name or "afk-hub" in name:
            d.close()
            continue
        caps = d.capabilities()
        if evdev.ecodes.EV_KEY in caps or evdev.ecodes.EV_REL in caps:
            devs.append(d)
        else:
            d.close()
    except Exception:
        pass

if not devs:
    print("Error: Tidak ada input device yang bisa dibaca! Pastikan user tergabung di grup input.", file=sys.stderr)
    sys.exit(2)

dev_map = {d.fd: d for d in devs}
running = True


def sig_handler(sig, frame):
    global running
    running = False


signal.signal(signal.SIGINT, sig_handler)
signal.signal(signal.SIGTERM, sig_handler)

parent = os.path.dirname(os.path.abspath(out_file))
if parent:
    os.makedirs(parent, exist_ok=True)

start_time = time.time()
print(f"Perekaman dimulai pada {len(devs)} device -> {out_file}", flush=True)

try:
    with open(out_file, "w") as f:
        while running:
            try:
                r, _, _ = select.select(list(dev_map.keys()), [], [], 0.05)
            except (OSError, ValueError):
                break
            for fd in r:
                dev = dev_map[fd]
                try:
                    for ev in dev.read():
                        now_ms = int((time.time() - start_time) * 1000)
                        if ev.type == evdev.ecodes.EV_KEY:
                            if ev.code in exclude_codes:
                                continue
                            if ev.value in [0, 1]:
                                f.write(f"EV_KEY {ev.code} {ev.value} {now_ms}\n")
                                f.flush()
                        elif ev.type == evdev.ecodes.EV_REL:
                            f.write(f"EV_REL {ev.code} {ev.value} {now_ms}\n")
                            f.flush()
                except OSError:
                    # device unplugged
                    dev_map.pop(fd, None)
                except Exception:
                    pass
finally:
    for d in devs:
        try:
            d.close()
        except Exception:
            pass

print("Perekaman selesai.", flush=True)

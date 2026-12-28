# Linux AFK Game Studio

An integrated automation environment and hardware-optimized sandbox for running background games (Roblox, Minecraft Bedrock, etc.) on Linux under X11 and Wayland (Hyprland, Sway, KDE, GNOME via XWayland).

---

## Capabilities

1. **Hardware-Optimized Sandbox (Gamescope)**
   - Isolated X11 display session. The primary laptop cursor and keyboard remain completely free for typing, work, and browsing.
   - Configurable resolution presets (800x450, 960x540, 1280x720, 1600x900, 1920x1080) and frame rate caps (10, 15, 20, 30, 60 FPS) to minimize CPU/GPU draw and battery consumption during long AFK sessions.
   - Built-in NVIDIA explicit sync and composition workarounds to eliminate flickering.
   - Relative 3D camera look mode (`--force-grab-cursor`) toggleable per game; `Super + G` is gamescope's built-in keyboard/mouse grab toggle.
   - Launch is isolated in its own process group; stopping the instance terminates gamescope and the game together.

2. **TinyTask Macro Engine**
   - Direct kernel event recorder via Linux `evdev` supporting mouse movement, clicks, and keyboard strokes without XRecord limitations (hotkeys F8/F9/F10 are excluded from recordings).
   - Millisecond-resolution C playback engine (`tinytask-play`) using XTest, with interruptible timing and graceful `SIGINT`/`SIGTERM` stop.
   - Named profile management (`.rec` files), speed multipliers (0.5x, 1x, 1.5x, 2x, 4x) and an optional max idle-gap clamp for long pauses in recordings.

3. **AutoClicker**
   - Millisecond-precision click intervals (compensated for click duration).
   - Button selection (Left, Right, Middle) and click type (Single, Double).
   - Dynamic location (current cursor position) or fixed target coordinates (X, Y).
   - Uses in-process XTest (`libX11`/`libXtst` via ctypes) and falls back to `xdotool`.

4. **AutoHotkey (.ahk) & Scripting Engine**
   - Built-in interpreter for common AHK v1/v2 commands: `Click`, `Sleep`, `Send`/`SendInput`/`SendPlay`, `MouseMove`, nested `Loop [, count]`, `Break`, `If`/`IfNot`, variable assignment (`name := value`), `;` and `/* */` comments.
   - Integrated editor with preset anti-AFK templates (camera jiggle, jump-step, click loops).
   - Python scripting support with standard xdotool bindings.
   - `Sleep` is interruptible so Stop reacts immediately.

5. **Global System Hotkeys**
   - `F8`: Toggle Macro Recording
   - `F9`: Toggle Macro Playback
   - `F10`: Toggle AutoClicker
   - `Super + G`: handled by gamescope (toggle keyboard/mouse grab of the sandbox)

6. **AFK Optimizer**
   - Toggleable low-power preset applied automatically when a sandbox instance starts, and restored on stop:
     - **gamescope min mode**: adds `--framerate-limit <fps>` and drops `--force-composition` (less compositing CPU), while keeping the output size/refresh pin.
     - **Sober config** (`~/.var/app/org.vinegarhq.Sober/config/sober/config.json`): `graphics_optimization_mode = "performance"`, disables Discord RPC / gamemode / HiDPI, removes obsolete `DFIntTaskSchedulerTargetFps`/`FFlagExample` fflags, and sets Sober's documented whitelisted low-quality fflags (`DFIntDebugFRMQualityLevelOverride=0`, `DFFlagTextureQualityOverrideEnabled=true`, `DFIntTextureQualityOverride=0`).
     - **Roblox settings** (`GlobalBasicSettings_13.xml`): `GraphicsQualityLevel=1`, `SavedQualityLevel=1`, `FramerateCap=10`, `MaxQualityEnabled=false`.
     - **System power profile**: `powerprofilesctl set power-saver` (works without root via polkit); restored to the previous profile on stop.
   - Every modified file is backed up under `~/.config/afk-hub/backups/` before changes and restored from the session backup when the instance stops (`Restore on stop` toggle).
   - Each sub-optimization can be toggled individually in the AFK OPTIMIZER panel.

7. **Persistence & Diagnostics**
   - All UI settings (game, resolution, FPS, grab mode, macro profile, speed, loop, clicker settings, idle-gap clamp, optimizer toggles) are persisted to `~/.config/afk-hub/config.json`.
   - Single-instance lock (`/tmp/afk-hub-$UID.lock`).
   - Activity log in the GUI plus rotating log at `~/.config/afk-hub/afk-hub.log`.

---

## Dependencies

### Arch Linux / CachyOS / Manjaro
```bash
sudo pacman -S gamescope gcc python-gobject python-evdev libxtst libx11 xdotool
```

### Ubuntu / Debian / Pop!_OS
```bash
sudo apt update
sudo apt install gamescope gcc python3-gi python3-evdev libxtst-dev libx11-dev xdotool
```

### Fedora
```bash
sudo dnf install gamescope gcc python3-gobject python3-evdev libXtst-devel libX11-devel xdotool
```

> **Input Permissions (evdev):**
> To record events and use global hotkeys without root privileges, ensure your user belongs to the `input` group:
> ```bash
> sudo usermod -aG input $USER
> ```
> Log out and log back in for changes to take effect. Without it, the GUI still runs, but recording and F8/F9/F10 hotkeys are disabled (a message is shown in the activity log).

---

## Installation

```bash
git clone https://github.com/RikiDeh/linux-afk-hub.git
cd linux-afk-hub
chmod +x install.sh
./install.sh
```

Launch the application:
```bash
afk-hub
```

---

## Project Structure

```text
linux-afk-hub/
├── install.sh              # Build and installation script
├── README.md               # Technical reference and usage documentation
├── assets/
│   └── afk-hub.desktop     # Desktop application entry (@HOME@ placeholder)
└── src/
    ├── afk-hub.py           # Main GTK3 interface and orchestration runtime
    ├── afk_hub_core.py      # Config schema/merge, logging, display IPC helpers
    ├── afk_hub_optimizer.py # AFK Optimizer: Sober config/settings, power profile, gamescope args
    ├── afk_hub_x11.py       # In-process XTest input (libX11/libXtst via ctypes)
    ├── ahk_engine.py        # AutoHotkey parser and execution engine
    ├── tinytask-rec.py      # Linux evdev input recorder
    └── tinytask-play.c      # Low-overhead C playback binary
```

## Config & Logs

- Config: `~/.config/afk-hub/config.json`
- Macros: `~/.config/afk-hub/macros/*.rec`
- Logs: `~/.config/afk-hub/afk-hub.log`
- Optimizer backups: `~/.config/afk-hub/backups/*.bak`
- Active sandbox display: `/tmp/afk_gamescope_display_<uid>.txt` (removed when the instance stops)

> **Wayland note:** `xdotool`/XTest input requires XWayland (`DISPLAY` available). Gamescope's nested Xwayland provides this automatically for the sandbox; native Wayland sessions without XWayland are not supported.

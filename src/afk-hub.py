#!/usr/bin/env python3
"""
Linux AFK Game Studio
Integrated single-window architecture and clean desktop design.
Zero visual noise, focused utility.
"""
import os
import signal
import subprocess
import sys
import threading
import time

import gi
gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gtk, Gdk, GLib, Pango

APP_DIR = os.path.dirname(os.path.abspath(__file__))
if APP_DIR not in sys.path:
    sys.path.insert(0, APP_DIR)

import logging

from afk_hub_core import (
    CONFIG_DIR, CONFIG_FILE, DISPLAY_IPC_FILE, MACROS_DIR,
    DEFAULT_CONFIG, RESOLUTIONS, FPS_CHOICES, SPEEDS,
    CLICK_BUTTONS, CLICK_TYPES, CLICK_LOCATIONS,
    acquire_single_instance, clear_display_ipc, format_duration, load_config,
    resolve_target_display, save_config, setup_logging, validate_display,
)
from afk_hub_x11 import X11Input
from ahk_engine import ParseError, run_ahk
import afk_hub_optimizer as optimizer

log = logging.getLogger("afk-hub")

os.makedirs(MACROS_DIR, exist_ok=True)

CSS_DATA = b"""
/* Strict clean desktop palette - no decorative noise */
window {
    background-color: #16181d;
    color: #d8dbe2;
    font-family: system-ui, sans-serif;
    font-size: 12px;
}

.top-bar {
    background-color: #1b1e25;
    border-bottom: 1px solid #282c37;
    padding: 8px 12px;
}

.title-text {
    font-weight: 700;
    font-size: 13px;
    color: #ffffff;
    letter-spacing: -0.01em;
}

.badge {
    padding: 2px 8px;
    border-radius: 4px;
    font-size: 11px;
    font-weight: 600;
}
.badge-idle {
    background: #232732;
    color: #7d8597;
}
.badge-running {
    background: #19382b;
    color: #4ade80;
}
.badge-recording {
    background: #3e1e24;
    color: #f87171;
}

.panel-card {
    background-color: #1b1e25;
    border: 1px solid #282c37;
    border-radius: 6px;
    padding: 12px;
}

.panel-title {
    font-size: 11px;
    font-weight: 700;
    color: #7d8597;
    margin-bottom: 8px;
}

/* Button semantics */
button {
    background: #232732;
    color: #d8dbe2;
    border: 1px solid #333846;
    border-radius: 4px;
    padding: 6px 12px;
    font-weight: 600;
    transition: background 120ms ease, border-color 120ms ease;
}
button:hover {
    background: #2c313f;
    border-color: #404759;
}
button:active {
    background: #1c202a;
}
button:disabled {
    opacity: 0.4;
}

.btn-accent {
    background: #2563eb;
    color: #ffffff;
    border: 1px solid #3b82f6;
}
.btn-accent:hover {
    background: #1d4ed8;
}

.btn-stop {
    background: #b91c1c;
    color: #ffffff;
    border: 1px solid #dc2626;
}
.btn-stop:hover {
    background: #991b1b;
}

.btn-action {
    background: #15803d;
    color: #ffffff;
    border: 1px solid #16a34a;
}
.btn-action:hover {
    background: #166534;
}

entry, spinbutton {
    background: #121418;
    color: #d8dbe2;
    border: 1px solid #282c37;
    border-radius: 4px;
    padding: 5px 8px;
}
entry:focus, spinbutton:focus {
    border-color: #3b82f6;
}

combobox button {
    background: #121418;
    border: 1px solid #282c37;
    color: #d8dbe2;
    padding: 4px 8px;
}

/* Tab strip clean styling */
stackswitcher button {
    background: transparent;
    border: none;
    border-bottom: 2px solid transparent;
    border-radius: 0;
    color: #7d8597;
    padding: 8px 14px;
    font-weight: 600;
}
stackswitcher button:checked {
    background: transparent;
    color: #3b82f6;
    border-bottom: 2px solid #3b82f6;
}

.telemetry-strip {
    background: #121418;
    border-top: 1px solid #222630;
    padding: 6px 12px;
    font-size: 11px;
    color: #7d8597;
}

.log-view {
    background: #121418;
    color: #b8bfcc;
    font-family: monospace;
    font-size: 11px;
}
.log-view text {
    background: #121418;
    color: #b8bfcc;
}

.hint-label {
    font-size: 11px;
    color: #7d8597;
}
"""


class AFKStudioApp(Gtk.Window):
    def __init__(self):
        super().__init__(title="AFK Game Studio")
        self.set_default_size(720, 640)
        self.set_position(Gtk.WindowPosition.CENTER)
        self.set_border_width(0)

        self.config = load_config()
        self._save_timer_id = None
        self._loading_ui = False

        self.game_proc = None
        self.rec_proc = None
        self.play_thread = None
        self.clicker_thread = None
        self.script_thread = None

        self.is_recording = False
        self.is_playing = False
        self.is_clicker_running = False
        self.is_script_running = False

        self._shutdown_event = threading.Event()
        self._saved_power_profile = None
        self.target_display = resolve_target_display()
        self.afk_start_time = None
        self.loop_count = 0

        provider = Gtk.CssProvider()
        provider.load_from_data(CSS_DATA)
        Gtk.StyleContext.add_provider_for_screen(
            Gdk.Screen.get_default(),
            provider,
            Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION,
        )

        self.build_ui()
        self.apply_config_to_ui()
        self.connect("destroy", self.on_destroy)
        self.start_background_watcher()
        self.start_hotkey_listener()

    # ----------------- CONFIG -----------------

    def save_config_now(self):
        if self._save_timer_id is not None:
            GLib.source_remove(self._save_timer_id)
            self._save_timer_id = None
        save_config(self.config)

    def schedule_save(self, *_args):
        if self._loading_ui:
            return
        if self._save_timer_id is not None:
            GLib.source_remove(self._save_timer_id)
        self._save_timer_id = GLib.timeout_add(400, self._flush_save)

    def _flush_save(self):
        self._save_timer_id = None
        save_config(self.config)
        return False

    def sync_config_from_ui(self, *_args):
        if self._loading_ui or not hasattr(self, "cmb_game"):
            return
        idx = self.cmb_game.get_active()
        self.config["selected_game"] = min(max(0, idx), len(self.config["games"]))
        res = self.cmb_res.get_active_text()
        if res:
            self.config["resolution"] = res
        fps_text = self.cmb_fps.get_active_text()
        if fps_text:
            self.config["fps"] = int(fps_text.replace(" FPS", ""))
        self.config["grab"] = self.chk_grab.get_active()
        if idx < len(self.config["games"]):
            self.config["games"][idx]["grab"] = self.config["grab"]
        speed = self.cmb_speed.get_active_text()
        if speed:
            self.config["speed"] = speed
        self.config["continuous_loop"] = self.chk_loop.get_active()
        self.config["max_idle_gap_ms"] = int(self.spn_gap.get_value())
        prof = self.cmb_profile.get_active_text()
        if prof:
            self.config["active_macro"] = prof
        self.config["clicker"] = {
            "interval_ms": int(self.spn_interval.get_value()),
            "button": self.cmb_click_btn.get_active_text() or "Left",
            "click_type": self.cmb_click_type.get_active_text() or "Single Click",
            "location": self.cmb_click_loc.get_active_text() or "Current Cursor Position",
            "x": int(self.spn_x.get_value()),
            "y": int(self.spn_y.get_value()),
        }
        self.config["optimize_min_mode"] = self.chk_opt_gs.get_active()
        self.config["afk_optimizer"] = {
            "enabled": self.chk_opt.get_active(),
            "sober_config": self.chk_opt_sober_cfg.get_active(),
            "sober_settings": self.chk_opt_sober_set.get_active(),
            "power_profile": self.chk_opt_power.get_active(),
            "restore_on_exit": self.chk_opt_restore.get_active(),
        }
        self.schedule_save()

    def apply_config_to_ui(self):
        self._loading_ui = True
        try:
            c = self.config
            self.cmb_game.set_active(min(c.get("selected_game", 0), len(c["games"])))
            self.chk_grab.set_active(c.get("grab", True))
            if c.get("speed") in SPEEDS:
                self.cmb_speed.set_active(SPEEDS.index(c["speed"]))
            self.chk_loop.set_active(c.get("continuous_loop", True))
            self.spn_gap.set_value(c.get("max_idle_gap_ms", 0))
            clicker = c["clicker"]
            self.spn_interval.set_value(clicker["interval_ms"])
            self.cmb_click_btn.set_active(CLICK_BUTTONS.index(clicker["button"]))
            self.cmb_click_type.set_active(CLICK_TYPES.index(clicker["click_type"]))
            self.cmb_click_loc.set_active(CLICK_LOCATIONS.index(clicker["location"]))
            self.spn_x.set_value(clicker["x"])
            self.spn_y.set_value(clicker["y"])
            self.coord_box.set_visible(CLICK_LOCATIONS.index(clicker["location"]) == 1)
            self.ent_custom.set_visible(c.get("selected_game", 0) == len(c["games"]))
            opt = c["afk_optimizer"]
            self.chk_opt.set_active(opt["enabled"])
            self.chk_opt_sober_cfg.set_active(opt["sober_config"])
            self.chk_opt_sober_set.set_active(opt["sober_settings"])
            self.chk_opt_power.set_active(opt["power_profile"])
            self.chk_opt_restore.set_active(opt["restore_on_exit"])
            self.chk_opt_gs.set_active(c.get("optimize_min_mode", True))
        finally:
            self._loading_ui = False
        self.update_display_label()

    # ----------------- UI -----------------

    def build_ui(self):
        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.add(root)

        # 1. Header Bar
        top_bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL)
        top_bar.get_style_context().add_class("top-bar")

        title = Gtk.Label(label="AFK Game Studio")
        title.get_style_context().add_class("title-text")
        top_bar.pack_start(title, False, False, 0)

        hotkey_hint = Gtk.Label(label="F8 Record · F9 Play · F10 Clicker · Super+G Grab")
        hotkey_hint.set_margin_start(16)
        hotkey_hint.get_style_context().add_class("hint-label")
        hotkey_hint.set_ellipsize(Pango.EllipsizeMode.END)
        top_bar.pack_start(hotkey_hint, False, False, 0)

        self.badge_status = Gtk.Label(label="IDLE")
        self.badge_status.get_style_context().add_class("badge")
        self.badge_status.get_style_context().add_class("badge-idle")
        top_bar.pack_end(self.badge_status, False, False, 0)

        root.pack_start(top_bar, False, False, 0)

        # 2. Main Workspace
        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        body.set_margin_top(10)
        body.set_margin_bottom(10)
        body.set_margin_start(12)
        body.set_margin_end(12)
        root.pack_start(body, True, True, 0)

        # Sandbox Launcher Card
        launcher_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        launcher_card.get_style_context().add_class("panel-card")

        l_title = Gtk.Label(label="INSTANCE SETTINGS")
        l_title.get_style_context().add_class("panel-title")
        l_title.set_halign(Gtk.Align.START)
        launcher_card.pack_start(l_title, False, False, 0)

        grid = Gtk.Grid()
        grid.set_column_spacing(10)
        grid.set_row_spacing(6)

        lbl_game = Gtk.Label(label="Game:")
        lbl_game.set_halign(Gtk.Align.START)
        grid.attach(lbl_game, 0, 0, 1, 1)

        self.cmb_game = Gtk.ComboBoxText()
        for g in self.config["games"]:
            self.cmb_game.append_text(g["name"])
        self.cmb_game.append_text("Custom Command...")
        self.cmb_game.set_active(0)
        self.cmb_game.connect("changed", self.on_game_changed)
        grid.attach(self.cmb_game, 1, 0, 1, 1)

        lbl_res = Gtk.Label(label="Resolution:")
        lbl_res.set_halign(Gtk.Align.START)
        grid.attach(lbl_res, 2, 0, 1, 1)

        self.cmb_res = Gtk.ComboBoxText()
        for r in RESOLUTIONS:
            self.cmb_res.append_text(r)
        curr_res = self.config.get("resolution", "960x540")
        self.cmb_res.set_active(RESOLUTIONS.index(curr_res) if curr_res in RESOLUTIONS else 1)
        self.cmb_res.connect("changed", self.sync_config_from_ui)
        grid.attach(self.cmb_res, 3, 0, 1, 1)

        lbl_fps = Gtk.Label(label="FPS Cap:")
        lbl_fps.set_halign(Gtk.Align.START)
        grid.attach(lbl_fps, 0, 1, 1, 1)

        self.cmb_fps = Gtk.ComboBoxText()
        for f in FPS_CHOICES:
            self.cmb_fps.append_text(f + " FPS")
        curr_fps = str(self.config.get("fps", 15))
        self.cmb_fps.set_active(FPS_CHOICES.index(curr_fps) if curr_fps in FPS_CHOICES else 1)
        self.cmb_fps.connect("changed", self.sync_config_from_ui)
        grid.attach(self.cmb_fps, 1, 1, 1, 1)

        self.chk_grab = Gtk.CheckButton(label="3D Relative Camera Look")
        self.chk_grab.connect("toggled", self.sync_config_from_ui)
        grid.attach(self.chk_grab, 2, 1, 2, 1)

        self.ent_custom = Gtk.Entry()
        self.ent_custom.set_placeholder_text("Executable or command (e.g. wine /path/to/game.exe)")
        self.ent_custom.set_no_show_all(True)
        grid.attach(self.ent_custom, 0, 2, 4, 1)

        launcher_card.pack_start(grid, False, False, 0)

        self.btn_launch = Gtk.Button(label="Launch Sandbox Instance")
        self.btn_launch.get_style_context().add_class("btn-accent")
        self.btn_launch.connect("clicked", self.toggle_game_instance)
        launcher_card.pack_start(self.btn_launch, False, False, 4)

        body.pack_start(launcher_card, False, False, 0)

        # AFK Optimizer Card
        opt_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        opt_card.get_style_context().add_class("panel-card")

        opt_title = Gtk.Label(label="AFK OPTIMIZER")
        opt_title.get_style_context().add_class("panel-title")
        opt_title.set_halign(Gtk.Align.START)
        opt_card.pack_start(opt_title, False, False, 0)

        opt_row1 = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        self.chk_opt = Gtk.CheckButton(label="Enable optimizer")
        self.chk_opt.connect("toggled", self.sync_config_from_ui)
        opt_row1.pack_start(self.chk_opt, False, False, 0)
        self.chk_opt_gs = Gtk.CheckButton(label="gamescope min mode")
        self.chk_opt_gs.set_tooltip_text(
            "Pakai --framerate-limit dan tanpa --force-composition (lebih hemat CPU)"
        )
        self.chk_opt_gs.connect("toggled", self.sync_config_from_ui)
        opt_row1.pack_start(self.chk_opt_gs, False, False, 0)
        opt_card.pack_start(opt_row1, False, False, 0)

        opt_row2 = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        self.chk_opt_sober_cfg = Gtk.CheckButton(label="Sober: graphics=performance")
        self.chk_opt_sober_cfg.connect("toggled", self.sync_config_from_ui)
        opt_row2.pack_start(self.chk_opt_sober_cfg, False, False, 0)
        self.chk_opt_sober_set = Gtk.CheckButton(label="Sober: quality 1 / cap 10 FPS")
        self.chk_opt_sober_set.connect("toggled", self.sync_config_from_ui)
        opt_row2.pack_start(self.chk_opt_sober_set, False, False, 0)
        opt_card.pack_start(opt_row2, False, False, 0)

        opt_row3 = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        self.chk_opt_power = Gtk.CheckButton(label="System: power profile -> power-saver")
        self.chk_opt_power.connect("toggled", self.sync_config_from_ui)
        opt_row3.pack_start(self.chk_opt_power, False, False, 0)
        self.chk_opt_restore = Gtk.CheckButton(label="Restore on stop")
        self.chk_opt_restore.connect("toggled", self.sync_config_from_ui)
        opt_row3.pack_start(self.chk_opt_restore, False, False, 0)
        opt_card.pack_start(opt_row3, False, False, 0)

        body.pack_start(opt_card, False, False, 0)

        # Automation Stack / Mode Switcher
        auto_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        auto_card.get_style_context().add_class("panel-card")

        self.stack = Gtk.Stack()
        self.stack.set_transition_type(Gtk.StackTransitionType.CROSSFADE)
        self.stack.set_transition_duration(120)

        switcher = Gtk.StackSwitcher()
        switcher.set_stack(self.stack)
        switcher.set_halign(Gtk.Align.START)
        auto_card.pack_start(switcher, False, False, 0)

        tab_tinytask = self.build_tinytask_tab()
        self.stack.add_titled(tab_tinytask, "tinytask", "TinyTask Recorder")

        tab_clicker = self.build_clicker_tab()
        self.stack.add_titled(tab_clicker, "clicker", "AutoClicker")

        tab_script = self.build_script_tab()
        self.stack.add_titled(tab_script, "script", "Script & AHK")

        auto_card.pack_start(self.stack, True, True, 0)
        body.pack_start(auto_card, True, True, 0)

        # Activity log
        log_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        log_card.get_style_context().add_class("panel-card")
        log_title = Gtk.Label(label="ACTIVITY LOG")
        log_title.get_style_context().add_class("panel-title")
        log_title.set_halign(Gtk.Align.START)
        log_card.pack_start(log_title, False, False, 0)

        self.txt_log = Gtk.TextView()
        self.txt_log.set_editable(False)
        self.txt_log.set_cursor_visible(False)
        self.txt_log.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
        self.txt_log.get_style_context().add_class("log-view")
        log_scroll = Gtk.ScrolledWindow()
        log_scroll.set_size_request(-1, 96)
        log_scroll.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        log_scroll.add(self.txt_log)
        log_card.pack_start(log_scroll, True, True, 0)
        body.pack_start(log_card, False, False, 0)

        # 3. Telemetry Status Bar
        footer = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL)
        footer.get_style_context().add_class("telemetry-strip")

        self.lbl_time = Gtk.Label(label="AFK Duration: 00:00:00")
        footer.pack_start(self.lbl_time, False, False, 0)

        self.lbl_loops = Gtk.Label(label=" | Loops: 0")
        footer.pack_start(self.lbl_loops, False, False, 0)

        self.lbl_disp = Gtk.Label(label=f" | Display: {self.target_display}")
        footer.pack_start(self.lbl_disp, False, False, 0)

        self.lbl_msg = Gtk.Label(label="Ready")
        self.lbl_msg.set_halign(Gtk.Align.END)
        self.lbl_msg.set_ellipsize(Pango.EllipsizeMode.START)
        footer.pack_end(self.lbl_msg, True, True, 0)

        root.pack_end(footer, False, False, 0)

    def build_tinytask_tab(self):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        box.set_margin_top(6)

        row_prof = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        lbl_p = Gtk.Label(label="Profile:")
        row_prof.pack_start(lbl_p, False, False, 0)

        self.cmb_profile = Gtk.ComboBoxText()
        self.refresh_profiles()
        self.cmb_profile.connect("changed", self.on_profile_changed)
        row_prof.pack_start(self.cmb_profile, True, True, 0)

        btn_new = Gtk.Button(label="New Profile")
        btn_new.connect("clicked", self.create_profile_dialog)
        row_prof.pack_start(btn_new, False, False, 0)
        box.pack_start(row_prof, False, False, 0)

        row_act = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        row_act.set_homogeneous(True)

        self.btn_rec = Gtk.Button(label="Record (F8)")
        self.btn_rec.connect("clicked", self.toggle_record)
        row_act.pack_start(self.btn_rec, True, True, 0)

        self.btn_play = Gtk.Button(label="Play (F9)")
        self.btn_play.get_style_context().add_class("btn-action")
        self.btn_play.connect("clicked", self.toggle_play)
        row_act.pack_start(self.btn_play, True, True, 0)

        box.pack_start(row_act, False, False, 0)

        row_opt = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        self.chk_loop = Gtk.CheckButton(label="Continuous Loop")
        self.chk_loop.set_active(True)
        self.chk_loop.connect("toggled", self.sync_config_from_ui)
        row_opt.pack_start(self.chk_loop, False, False, 0)

        lbl_s = Gtk.Label(label="Speed:")
        row_opt.pack_start(lbl_s, False, False, 0)

        self.cmb_speed = Gtk.ComboBoxText()
        for s in SPEEDS:
            self.cmb_speed.append_text(s)
        self.cmb_speed.set_active(1)
        self.cmb_speed.connect("changed", self.sync_config_from_ui)
        row_opt.pack_start(self.cmb_speed, False, False, 0)

        box.pack_start(row_opt, False, False, 0)

        row_gap = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        lbl_gap = Gtk.Label(label="Max idle gap (ms, 0 = none):")
        row_gap.pack_start(lbl_gap, False, False, 0)
        self.spn_gap = Gtk.SpinButton.new_with_range(0, 600000, 100)
        self.spn_gap.set_value(self.config.get("max_idle_gap_ms", 0))
        self.spn_gap.set_tooltip_text(
            "Selama perekaman, gap antar-event di atas nilai ini dipotong saat playback"
        )
        self.spn_gap.connect("value-changed", self.sync_config_from_ui)
        row_gap.pack_start(self.spn_gap, False, False, 0)
        box.pack_start(row_gap, False, False, 0)

        return box

    def build_clicker_tab(self):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        box.set_margin_top(6)

        grid = Gtk.Grid()
        grid.set_column_spacing(10)
        grid.set_row_spacing(6)

        lbl_i = Gtk.Label(label="Interval (ms):")
        lbl_i.set_halign(Gtk.Align.START)
        grid.attach(lbl_i, 0, 0, 1, 1)

        self.spn_interval = Gtk.SpinButton.new_with_range(1, 60000, 10)
        self.spn_interval.set_value(self.config["clicker"].get("interval_ms", 100))
        self.spn_interval.connect("value-changed", self.sync_config_from_ui)
        grid.attach(self.spn_interval, 1, 0, 1, 1)

        lbl_b = Gtk.Label(label="Button:")
        lbl_b.set_halign(Gtk.Align.START)
        grid.attach(lbl_b, 2, 0, 1, 1)

        self.cmb_click_btn = Gtk.ComboBoxText()
        for b in CLICK_BUTTONS:
            self.cmb_click_btn.append_text(b)
        self.cmb_click_btn.set_active(0)
        self.cmb_click_btn.connect("changed", self.sync_config_from_ui)
        grid.attach(self.cmb_click_btn, 3, 0, 1, 1)

        lbl_t = Gtk.Label(label="Click Type:")
        lbl_t.set_halign(Gtk.Align.START)
        grid.attach(lbl_t, 0, 1, 1, 1)

        self.cmb_click_type = Gtk.ComboBoxText()
        for t in CLICK_TYPES:
            self.cmb_click_type.append_text(t)
        self.cmb_click_type.set_active(0)
        self.cmb_click_type.connect("changed", self.sync_config_from_ui)
        grid.attach(self.cmb_click_type, 1, 1, 1, 1)

        lbl_l = Gtk.Label(label="Position:")
        lbl_l.set_halign(Gtk.Align.START)
        grid.attach(lbl_l, 2, 1, 1, 1)

        self.cmb_click_loc = Gtk.ComboBoxText()
        for loc in CLICK_LOCATIONS:
            self.cmb_click_loc.append_text(loc)
        self.cmb_click_loc.set_active(0)
        self.cmb_click_loc.connect("changed", self.on_click_loc_changed)
        grid.attach(self.cmb_click_loc, 3, 1, 1, 1)

        self.coord_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        self.spn_x = Gtk.SpinButton.new_with_range(0, 3840, 1)
        self.spn_y = Gtk.SpinButton.new_with_range(0, 2160, 1)
        self.spn_x.connect("value-changed", self.sync_config_from_ui)
        self.spn_y.connect("value-changed", self.sync_config_from_ui)
        self.coord_box.pack_start(Gtk.Label(label="X:"), False, False, 0)
        self.coord_box.pack_start(self.spn_x, False, False, 0)
        self.coord_box.pack_start(Gtk.Label(label="Y:"), False, False, 0)
        self.coord_box.pack_start(self.spn_y, False, False, 0)
        self.coord_box.set_no_show_all(True)
        grid.attach(self.coord_box, 2, 2, 2, 1)

        box.pack_start(grid, False, False, 0)

        self.btn_clicker = Gtk.Button(label="Start AutoClicker (F10)")
        self.btn_clicker.get_style_context().add_class("btn-action")
        self.btn_clicker.connect("clicked", self.toggle_autoclicker)
        box.pack_start(self.btn_clicker, False, False, 4)

        return box

    def build_script_tab(self):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        box.set_margin_top(6)

        row_tpl = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        row_tpl.pack_start(Gtk.Label(label="Template:"), False, False, 0)

        self.cmb_template = Gtk.ComboBoxText()
        self.cmb_template.append_text("Roblox: Anti-AFK Camera Jiggle (AHK)")
        self.cmb_template.append_text("Roblox: Forward Step & Space (AHK)")
        self.cmb_template.append_text("Mining: Click Loop (AHK)")
        self.cmb_template.append_text("Python: Custom Script")
        self.cmb_template.set_active(0)
        self.cmb_template.connect("changed", self.load_script_template)
        row_tpl.pack_start(self.cmb_template, True, True, 0)
        box.pack_start(row_tpl, False, False, 0)

        self.txt_script = Gtk.TextView()
        self.txt_script.set_monospace(True)
        scroll = Gtk.ScrolledWindow()
        scroll.set_size_request(-1, 130)
        scroll.add(self.txt_script)
        box.pack_start(scroll, True, True, 0)

        self.btn_script = Gtk.Button(label="Execute Script")
        self.btn_script.get_style_context().add_class("btn-accent")
        self.btn_script.connect("clicked", self.toggle_script)
        box.pack_start(self.btn_script, False, False, 0)

        self.load_script_template(self.cmb_template)
        return box

    # ----------------- LOG -----------------

    def log_line(self, msg):
        """Append a timestamped line to the activity log (must run on GTK thread)."""
        stamp = time.strftime("%H:%M:%S")
        buf = self.txt_log.get_buffer()
        buf.insert(buf.get_end_iter(), f"[{stamp}] {msg}\n")
        self.lbl_msg.set_text(msg)
        mark = buf.create_mark(None, buf.get_end_iter(), False)
        self.txt_log.scroll_mark_onscreen(mark)
        buf.delete_mark(mark)
        log.info(msg)

    def log_from_thread(self, msg):
        GLib.idle_add(self.log_line, msg)

    # ----------------- EVENTS -----------------

    def on_game_changed(self, widget):
        idx = widget.get_active()
        is_custom = (idx == len(self.config["games"]))
        self.ent_custom.set_visible(is_custom)
        if not is_custom and 0 <= idx < len(self.config["games"]):
            self._loading_ui = True
            self.chk_grab.set_active(self.config["games"][idx].get("grab", True))
            self._loading_ui = False
            self.config["grab"] = self.chk_grab.get_active()
        self.sync_config_from_ui()

    def on_click_loc_changed(self, widget):
        self.coord_box.set_visible(widget.get_active() == 1)
        self.sync_config_from_ui()

    def refresh_profiles(self):
        self.cmb_profile.remove_all()
        files = sorted([f for f in os.listdir(MACROS_DIR) if f.endswith(".rec")])
        if not files:
            p = os.path.join(MACROS_DIR, "default.rec")
            open(p, "a").close()
            files = ["default.rec"]
        for f in files:
            self.cmb_profile.append_text(f)
        active = self.config.get("active_macro", "default.rec")
        self.cmb_profile.set_active(files.index(active) if active in files else 0)

    def on_profile_changed(self, widget):
        name = widget.get_active_text()
        if name:
            self.config["active_macro"] = name
        self.sync_config_from_ui()

    def create_profile_dialog(self, widget):
        dlg = Gtk.Dialog(title="New Profile", parent=self, flags=Gtk.DialogFlags.MODAL)
        dlg.add_buttons("Cancel", Gtk.ResponseType.CANCEL, "Create", Gtk.ResponseType.OK)
        entry = Gtk.Entry()
        entry.set_placeholder_text("profile_name")
        entry.set_margin_start(12)
        entry.set_margin_end(12)
        entry.set_margin_top(12)
        entry.set_margin_bottom(12)
        dlg.get_content_area().pack_start(entry, True, True, 0)
        dlg.show_all()
        res = dlg.run()
        name = entry.get_text().strip()
        dlg.destroy()

        if res == Gtk.ResponseType.OK and name:
            if not name.endswith(".rec"):
                name += ".rec"
            safe = os.path.basename(name)
            if safe != name or safe in (".", ".."):
                self.log_line("Nama profile tidak valid")
                return
            open(os.path.join(MACROS_DIR, safe), "a").close()
            self.refresh_profiles()
            files = sorted(f for f in os.listdir(MACROS_DIR) if f.endswith(".rec"))
            if safe in files:
                self.cmb_profile.set_active(files.index(safe))
            self.log_line(f"Profile dibuat: {safe}")

    def load_script_template(self, widget):
        idx = widget.get_active()
        buf = self.txt_script.get_buffer()
        if idx == 0:
            code = """; Roblox Anti-AFK Camera Jiggle
Loop {
    Send, {Right}
    Sleep, 400
    Send, {Left}
    Sleep, 400
    Sleep, 8000
}
"""
        elif idx == 1:
            code = """; Roblox Step & Jump
Loop {
    Send, {Space}
    Sleep, 300
    Send, w
    Sleep, 200
    Send, s
    Sleep, 200
    Sleep, 12000
}
"""
        elif idx == 2:
            code = """; Mining Click Loop
Loop, 50 {
    Click
    Sleep, 100
}
"""
        else:
            code = """# Python automation
import time, subprocess
while True:
    subprocess.run(["xdotool", "key", "space"])
    time.sleep(10)
"""
        buf.set_text(code)

    def get_actual_display(self):
        """Return a display that is currently alive (gamescope > env DISPLAY)."""
        return resolve_target_display(self.target_display)

    def update_display_label(self):
        self.lbl_disp.set_text(f" | Display: {self.target_display}")

    # ----------------- EXECUTION -----------------

    def toggle_game_instance(self, widget):
        if self.game_proc is None or self.game_proc.poll() is not None:
            idx = self.cmb_game.get_active()
            if idx == len(self.config["games"]):
                cmd = self.ent_custom.get_text().strip()
                if not cmd:
                    self.log_line("Enter a custom command")
                    return
            else:
                cmd = self.config["games"][idx]["cmd"]

            res = self.cmb_res.get_active_text()
            w, h = map(int, res.split("x"))
            fps = self.cmb_fps.get_active_text().replace(" FPS", "")

            self.apply_afk_optimizer()

            env = os.environ.copy()
            env["__GL_GSYNC_ALLOWED"] = "0"
            env["__GL_VRR_ALLOWED"] = "0"

            full_cmd = optimizer.build_gamescope_cmd(
                cmd, res, fps, self.chk_grab.get_active(), DISPLAY_IPC_FILE,
                optimize=self.chk_opt_gs.get_active(),
            )

            try:
                self.game_proc = subprocess.Popen(full_cmd, env=env, start_new_session=True)
                self.btn_launch.set_label("Stop Instance")
                self.btn_launch.get_style_context().remove_class("btn-accent")
                self.btn_launch.get_style_context().add_class("btn-stop")
                self.badge_status.set_text("RUNNING")
                self.badge_status.get_style_context().remove_class("badge-idle")
                self.badge_status.get_style_context().add_class("badge-running")

                self.afk_start_time = time.time()
                self.loop_count = 0
                self.lbl_loops.set_text(" | Loops: 0")
                self.log_line(f"Sandbox launched ({res} @ {fps}fps)")
            except Exception as e:
                log.exception("Launch failed")
                self.log_line(f"Launch failed: {e}")
        else:
            self.stop_game_instance()

    def stop_game_instance(self):
        proc = self.game_proc
        self.game_proc = None
        if proc and proc.poll() is None:
            try:
                os.killpg(proc.pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
            except Exception:
                proc.terminate()
            try:
                proc.wait(timeout=2)
            except Exception:
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except Exception:
                    proc.kill()
        clear_display_ipc()
        if self.config["afk_optimizer"].get("restore_on_exit", True):
            self.restore_afk_optimizer()
        self.reset_game_ui()
        self.update_display_label()

    # ----------------- AFK OPTIMIZER -----------------

    def apply_afk_optimizer(self):
        opt = self.config["afk_optimizer"]
        if not opt.get("enabled"):
            return
        if opt.get("sober_config"):
            try:
                changes = optimizer.apply_sober_config()
                if changes:
                    self.log_line("Sober config: " + "; ".join(changes))
                else:
                    self.log_line("Sober config sudah optimal")
            except Exception as e:
                log.exception("Optimizer sober config gagal")
                self.log_line(f"Optimizer: Sober config gagal: {e}")
        if opt.get("sober_settings"):
            try:
                changes = optimizer.apply_sober_settings()
                if changes:
                    self.log_line("Roblox settings: " + "; ".join(changes))
                else:
                    self.log_line("Roblox settings sudah optimal")
            except Exception as e:
                log.exception("Optimizer sober settings gagal")
                self.log_line(f"Optimizer: Roblox settings gagal: {e}")
        if opt.get("power_profile"):
            prev = optimizer.get_power_profile()
            if prev == "power-saver":
                self.log_line("Power profile sudah power-saver")
            else:
                self._saved_power_profile = prev
                msg = optimizer.set_power_profile("power-saver")
                self.log_line(f"Power profile: {prev} -> {msg}")

    def restore_afk_optimizer(self):
        opt = self.config["afk_optimizer"]
        if not opt.get("enabled"):
            return
        if opt.get("sober_config"):
            try:
                for msg in optimizer.restore_sober_config():
                    self.log_line(msg)
            except Exception as e:
                log.exception("Restore sober config gagal")
                self.log_line(f"Restore Sober config gagal: {e}")
        if opt.get("sober_settings"):
            try:
                for msg in optimizer.restore_sober_settings():
                    self.log_line(msg)
            except Exception as e:
                log.exception("Restore sober settings gagal")
                self.log_line(f"Restore Roblox settings gagal: {e}")
        if opt.get("power_profile"):
            prev = optimizer.get_power_profile()
            if prev == "power-saver":
                target = getattr(self, "_saved_power_profile", None) or "balanced"
                self.log_line(optimizer.set_power_profile(target))

    def reset_game_ui(self):
        self.btn_launch.set_label("Launch Sandbox Instance")
        self.btn_launch.get_style_context().remove_class("btn-stop")
        self.btn_launch.get_style_context().add_class("btn-accent")
        self.badge_status.set_text("IDLE")
        self.badge_status.get_style_context().remove_class("badge-running")
        self.badge_status.get_style_context().add_class("badge-idle")
        self.log_line("Instance stopped")

    def toggle_record(self, widget=None):
        prof = self.config.get("active_macro", "default.rec")
        path = os.path.join(MACROS_DIR, prof)

        if not self.is_recording:
            self.is_recording = True
            self.btn_rec.set_label("Stop Rec (F8)")
            self.btn_rec.get_style_context().add_class("btn-stop")
            self.btn_play.set_sensitive(False)
            self.badge_status.set_text("RECORDING")
            self.badge_status.get_style_context().remove_class("badge-idle")
            self.badge_status.get_style_context().add_class("badge-recording")
            self.log_line(f"Recording to {prof}...")

            rec_bin = os.path.join(APP_DIR, "tinytask-rec.py")
            if not os.path.exists(rec_bin):
                rec_bin = os.path.expanduser("~/.local/bin/tinytask-rec")
            try:
                self.rec_proc = subprocess.Popen(
                    [sys.executable, rec_bin, path, "--exclude", "F8,F9,F10"]
                )
            except Exception as e:
                log.exception("Record start failed")
                self.is_recording = False
                self._reset_record_ui()
                self.log_line(f"Record failed: {e}")
        else:
            self.is_recording = False
            self._reset_record_ui()

            if self.rec_proc:
                try:
                    self.rec_proc.send_signal(signal.SIGINT)
                    rc = self.rec_proc.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    self.rec_proc.kill()
                    rc = self.rec_proc.wait()
                except Exception:
                    rc = -1
                self.rec_proc = None
                if rc == 2:
                    self.log_line("Record failed: no input device (add user to `input` group)")
                    return

            count = 0
            if os.path.exists(path):
                with open(path, "r", encoding="utf-8") as fh:
                    count = sum(1 for _ in fh)
            self.log_line(f"Recorded {count} actions to {prof}")

    def _reset_record_ui(self):
        self.btn_rec.set_label("Record (F8)")
        self.btn_rec.get_style_context().remove_class("btn-stop")
        self.btn_play.set_sensitive(True)
        if self.game_proc and self.game_proc.poll() is None:
            self.badge_status.set_text("RUNNING")
            self.badge_status.get_style_context().remove_class("badge-recording")
            self.badge_status.get_style_context().add_class("badge-running")
        else:
            self.badge_status.set_text("IDLE")
            self.badge_status.get_style_context().remove_class("badge-recording")
            self.badge_status.get_style_context().add_class("badge-idle")

    def toggle_play(self, widget=None):
        prof = self.config.get("active_macro", "default.rec")
        path = os.path.join(MACROS_DIR, prof)

        if not self.is_playing:
            if not os.path.exists(path) or os.path.getsize(path) == 0:
                self.log_line(f"Profile {prof} is empty")
                return

            self.target_display = self.get_actual_display()
            self.update_display_label()
            self.is_playing = True
            self.btn_play.set_label("Stop Play (F9)")
            self.btn_play.get_style_context().remove_class("btn-action")
            self.btn_play.get_style_context().add_class("btn-stop")
            self.btn_rec.set_sensitive(False)

            speed = self.cmb_speed.get_active_text().replace("x", "")
            loop = self.chk_loop.get_active()
            max_gap = int(self.spn_gap.get_value())
            display = self.target_display

            self.play_thread = threading.Thread(
                target=self._play_worker,
                args=(path, speed, loop, max_gap, display),
                daemon=True,
            )
            self.play_thread.start()
        else:
            self.is_playing = False
            self.log_line("Stopping playback...")

    def _play_worker(self, path, speed, loop, max_gap, display):
        play_bin = os.path.join(APP_DIR, "tinytask-play")
        if not os.path.exists(play_bin):
            play_bin = os.path.expanduser("~/.local/bin/tinytask-play")
        env = os.environ.copy()
        env["DISPLAY"] = display

        while self.is_playing:
            self.loop_count += 1
            GLib.idle_add(self.lbl_loops.set_text, f" | Loops: {self.loop_count}")

            cmd = [play_bin, path, speed]
            if max_gap > 0:
                cmd.append(str(max_gap))
            try:
                proc = subprocess.Popen(cmd, env=env)
            except Exception as e:
                log.exception("Playback start failed")
                self.log_from_thread(f"Playback failed: {e}")
                break

            while proc.poll() is None:
                if not self.is_playing:
                    proc.terminate()
                    try:
                        proc.wait(timeout=2)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                    break
                time.sleep(0.05)

            if proc.poll() not in (None, 0, -15, 130, -2):
                self.log_from_thread(f"Playback exited with code {proc.returncode} on display {display}")

            if not loop or not self.is_playing:
                break
            time.sleep(0.3)

        self.is_playing = False
        GLib.idle_add(self._reset_play_ui)

    def _reset_play_ui(self):
        self.btn_play.set_label("Play (F9)")
        self.btn_play.get_style_context().remove_class("btn-stop")
        self.btn_play.get_style_context().add_class("btn-action")
        self.btn_rec.set_sensitive(True)
        self.log_line("Playback idle")

    def toggle_autoclicker(self, widget=None):
        if not self.is_clicker_running:
            self.target_display = self.get_actual_display()
            self.update_display_label()
            self.is_clicker_running = True
            self.btn_clicker.set_label("Stop AutoClicker (F10)")
            self.btn_clicker.get_style_context().remove_class("btn-action")
            self.btn_clicker.get_style_context().add_class("btn-stop")

            interval = max(0.001, self.spn_interval.get_value() / 1000.0)
            btn = ["Left", "Right", "Middle"][self.cmb_click_btn.get_active()]
            is_dbl = (self.cmb_click_type.get_active() == 1)
            is_fix = (self.cmb_click_loc.get_active() == 1)
            fx, fy = int(self.spn_x.get_value()), int(self.spn_y.get_value())
            display = self.target_display

            self.clicker_thread = threading.Thread(
                target=self._clicker_worker,
                args=(interval, btn, is_dbl, is_fix, fx, fy, display),
                daemon=True,
            )
            self.clicker_thread.start()
        else:
            self.is_clicker_running = False
            self.btn_clicker.set_label("Start AutoClicker (F10)")
            self.btn_clicker.get_style_context().remove_class("btn-stop")
            self.btn_clicker.get_style_context().add_class("btn-action")
            self.log_line("AutoClicker stopped")

    def _clicker_worker(self, interval, btn, is_dbl, is_fix, fx, fy, display):
        self.log_from_thread(
            f"AutoClicker active ({interval * 1000:.0f}ms, {btn}, {'double' if is_dbl else 'single'}) on {display}"
        )
        x11 = None
        try:
            x11 = X11Input(display)
        except Exception as e:
            log.warning("X11Input tidak tersedia (%s), fallback ke xdotool", e)

        env = os.environ.copy()
        env["DISPLAY"] = display
        try:
            while self.is_clicker_running:
                started = time.monotonic()
                try:
                    if x11 is not None:
                        if is_dbl:
                            x11.double_click(btn, fx if is_fix else None, fy if is_fix else None)
                        else:
                            x11.click(btn, fx if is_fix else None, fy if is_fix else None)
                    else:
                        self._clicker_xdotool(btn, is_dbl, is_fix, fx, fy, env)
                except Exception:
                    log.exception("Click gagal di display %s", display)
                elapsed = time.monotonic() - started
                remaining = interval - elapsed
                if remaining > 0:
                    time.sleep(remaining)
        finally:
            if x11 is not None:
                x11.close()

    @staticmethod
    def _clicker_xdotool(btn, is_dbl, is_fix, fx, fy, env):
        cmd = ["xdotool"]
        if is_fix:
            cmd += ["mousemove", str(fx), str(fy)]
        cmd += ["click"]
        if is_dbl:
            cmd += ["--repeat", "2", "--delay", "50"]
        btn_num = {"Left": "1", "Right": "3", "Middle": "2"}[btn]
        cmd += [btn_num]
        subprocess.run(cmd, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def toggle_script(self, widget=None):
        if not self.is_script_running:
            buf = self.txt_script.get_buffer()
            code = buf.get_text(buf.get_start_iter(), buf.get_end_iter(), True)
            if not code.strip():
                self.log_line("Script editor is empty")
                return

            self.target_display = self.get_actual_display()
            self.update_display_label()
            self.is_script_running = True
            self.btn_script.set_label("Stop Script")
            self.btn_script.get_style_context().remove_class("btn-accent")
            self.btn_script.get_style_context().add_class("btn-stop")

            self.script_thread = threading.Thread(
                target=self._script_worker, args=(code, self.target_display), daemon=True
            )
            self.script_thread.start()
        else:
            self.is_script_running = False
            self.log_line("Stopping script...")

    def _script_worker(self, code, display):
        self.log_from_thread(f"Script running on {display}...")
        try:
            if code.strip().startswith("# Python"):
                env = os.environ.copy()
                env["DISPLAY"] = display
                proc = subprocess.Popen([sys.executable, "-c", code], env=env, start_new_session=True)
                while self.is_script_running and proc.poll() is None:
                    time.sleep(0.05)
                if proc.poll() is None:
                    try:
                        os.killpg(proc.pid, signal.SIGTERM)
                    except Exception:
                        proc.terminate()
                    try:
                        proc.wait(timeout=2)
                    except subprocess.TimeoutExpired:
                        proc.kill()
            else:
                run_ahk(code, display, stop_check=lambda: not self.is_script_running, logger=log)
        except ParseError as e:
            self.log_from_thread(f"AHK error: {e}")
        except Exception as e:
            log.exception("Script error")
            self.log_from_thread(f"Script error: {e}")
        finally:
            self.is_script_running = False
            GLib.idle_add(self._reset_script_ui)

    def _reset_script_ui(self):
        self.btn_script.set_label("Execute Script")
        self.btn_script.get_style_context().remove_class("btn-stop")
        self.btn_script.get_style_context().add_class("btn-accent")
        self.log_line("Script stopped")

    # ----------------- DAEMON WATCHERS -----------------

    def start_background_watcher(self):
        def watcher():
            while not self._shutdown_event.is_set():
                self._shutdown_event.wait(1.0)
                if self._shutdown_event.is_set():
                    break
                disp = resolve_target_display(self.target_display)
                if disp != self.target_display:
                    self.target_display = disp
                    GLib.idle_add(self.update_display_label)
                if self.game_proc and self.game_proc.poll() is None and self.afk_start_time:
                    elapsed = int(time.time() - self.afk_start_time)
                    GLib.idle_add(self.lbl_time.set_text, f"AFK Duration: {format_duration(elapsed)}")
                elif self.game_proc and self.game_proc.poll() is not None:
                    self.game_proc = None
                    clear_display_ipc()
                    GLib.idle_add(self.reset_game_ui)
        t = threading.Thread(target=watcher, daemon=True)
        t.start()

    def start_hotkey_listener(self):
        def hotkey_loop():
            try:
                import evdev
            except ImportError:
                self.log_from_thread("evdev tidak terpasang: hotkey global F8/F9/F10 nonaktif")
                return
            devs = []
            for p in evdev.list_devices():
                try:
                    d = evdev.InputDevice(p)
                    if evdev.ecodes.EV_KEY in d.capabilities():
                        devs.append(d)
                    else:
                        d.close()
                except Exception:
                    pass
            if not devs:
                self.log_from_thread("No readable input device: hotkey F8/F9/F10 nonaktif (grup input?)")
                return

            dev_map = {d.fd: d for d in devs}
            try:
                while not self._shutdown_event.is_set():
                    import select
                    try:
                        r, _, _ = select.select(list(dev_map.keys()), [], [], 0.2)
                    except (OSError, ValueError):
                        break
                    for fd in r:
                        try:
                            for ev in dev_map[fd].read():
                                if ev.type == evdev.ecodes.EV_KEY and ev.value == 1:
                                    if ev.code == evdev.ecodes.KEY_F8:
                                        GLib.idle_add(self.toggle_record)
                                    elif ev.code == evdev.ecodes.KEY_F9:
                                        GLib.idle_add(self.toggle_play)
                                    elif ev.code == evdev.ecodes.KEY_F10:
                                        GLib.idle_add(self.toggle_autoclicker)
                        except OSError:
                            dev_map.pop(fd, None)
                        except Exception:
                            pass
            finally:
                for d in devs:
                    try:
                        d.close()
                    except Exception:
                        pass
        t = threading.Thread(target=hotkey_loop, daemon=True)
        t.start()

    def on_destroy(self, widget):
        self.save_config_now()
        self._shutdown_event.set()
        self.is_recording = False
        self.is_playing = False
        self.is_clicker_running = False
        self.is_script_running = False
        if self.rec_proc and self.rec_proc.poll() is None:
            try:
                self.rec_proc.send_signal(signal.SIGINT)
                self.rec_proc.wait(timeout=2)
            except Exception:
                self.rec_proc.kill()
        if self.game_proc and self.game_proc.poll() is None:
            self.stop_game_instance()
        clear_display_ipc()
        if Gtk.main_level() > 0:
            Gtk.main_quit()


def main():
    setup_logging()
    lock = acquire_single_instance()
    if lock is None:
        log.error("afk-hub sudah berjalan (lock: %s)", CONFIG_DIR)
        print("afk-hub sudah berjalan.", file=sys.stderr)
        return 1
    app = AFKStudioApp()
    app.show_all()
    try:
        Gtk.main()
    except KeyboardInterrupt:
        app.on_destroy(app)
    return 0


if __name__ == "__main__":
    sys.exit(main())

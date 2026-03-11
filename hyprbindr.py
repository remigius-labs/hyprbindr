#!/usr/bin/env python3
"""
HyprBindr - Visual Keybinding Manager for Omarchy/Hyprland

Bind apps to keyboard shortcuts like changing keybinds in a video game.
Add webapps with custom icons. Never touches your existing config.
"""

import gi
gi.require_version('Gtk', '4.0')
gi.require_version('Adw', '1')
gi.require_version('Gdk', '4.0')

from gi.repository import Gtk, Adw, Gio, Gdk, GLib
from pathlib import Path
import re
import os
import urllib.request
import threading
import subprocess

# Config paths
USER_BINDINGS = Path.home() / ".config" / "hypr" / "bindings.conf"
ICONS_DIR = Path.home() / ".local" / "share" / "applications" / "icons"
DESKTOP_DIR = Path.home() / ".local" / "share" / "applications"

# HyprBindr section marker
CONFIG_MARKER = "## HyprBindr"


class AppInfo:
    """Wrapper for application information."""
    def __init__(self, gio_app=None, name=None, icon=None, app_id=None, desktop_id=None, wm_class=None, executable=None):
        if gio_app:
            self.name = gio_app.get_name()
            self.icon = gio_app.get_icon()
            self.desktop_id = gio_app.get_id()
            self.app_id = self.desktop_id
            if self.app_id and self.app_id.endswith('.desktop'):
                self.app_id = self.app_id[:-8]
            # Get StartupWMClass and executable from desktop file
            if isinstance(gio_app, Gio.DesktopAppInfo):
                self.wm_class = gio_app.get_startup_wm_class() or self.app_id
                self.executable = gio_app.get_executable() or self.app_id
            else:
                self.wm_class = self.app_id
                self.executable = self.app_id
        else:
            self.name = name
            self.icon = icon
            self.app_id = app_id
            self.desktop_id = desktop_id
            self.wm_class = wm_class or app_id
            self.executable = executable or app_id


class Binding:
    """Represents a keybinding."""
    def __init__(self, modifiers, key, app_name, command, source="user"):
        self.modifiers = modifiers
        self.key = key
        self.app_name = app_name
        self.command = command
        self.source = source

    @property
    def keybind_str(self):
        return " + ".join(self.modifiers + [self.key])

    @property
    def hypr_modifiers(self):
        return " ".join(self.modifiers)


class BindingsManager:
    """Manages reading/writing Hyprland keybindings."""

    BINDD_PATTERN = re.compile(
        r'^bindd\s*=\s*([^,]+),\s*([^,]+),\s*([^,]+),\s*exec,\s*(.+)$',
        re.IGNORECASE
    )

    def __init__(self):
        self.user_bindings = {}
        self.system_bindings = {}
        self.name_bindings = {}
        self.reload()

    def reload(self):
        self.user_bindings.clear()
        self.system_bindings.clear()
        self.name_bindings.clear()

        # Load system defaults
        default_bindings = Path.home() / ".local" / "share" / "omarchy" / "default" / "hypr" / "bindings"
        if default_bindings.exists():
            for conf_file in default_bindings.glob("*.conf"):
                self._parse_file(conf_file, source="system")

        # Load user bindings
        if USER_BINDINGS.exists():
            self._parse_file(USER_BINDINGS, source="user")

    def _parse_file(self, path, source="user"):
        try:
            content = path.read_text()
        except Exception:
            return

        for line in content.splitlines():
            line = line.strip()
            if not line or line.startswith('#'):
                continue

            match = self.BINDD_PATTERN.match(line)
            if match:
                mods_str, key, app_name, command = match.groups()
                mods = [m.strip() for m in mods_str.strip().split() if m.strip()]
                key = key.strip()
                app_name = app_name.strip()
                command = command.strip()

                binding = Binding(mods, key, app_name, command, source)
                keybind_str = binding.keybind_str

                if source == "user":
                    self.user_bindings[keybind_str] = binding
                    self.name_bindings[app_name.lower()] = binding
                else:
                    self.system_bindings[keybind_str] = binding

    def get_binding_for_app(self, app_id, app_name=None):
        if app_name:
            binding = self.name_bindings.get(app_name.lower())
            if binding:
                return binding
        return None

    def check_conflict(self, modifiers, key):
        keybind_str = " + ".join(modifiers + [key])
        if keybind_str in self.user_bindings:
            return self.user_bindings[keybind_str]
        if keybind_str in self.system_bindings:
            return self.system_bindings[keybind_str]
        return None

    def save_binding(self, app, modifiers, key):
        """Save binding to HyprBindr section, cleaning up duplicates."""
        mod_str = " ".join(modifiers)
        key_pattern = f"{mod_str}, {key}"

        # Build command
        if app.wm_class == app.executable:
            cmd = f"omarchy-launch-or-focus {app.wm_class}"
        else:
            cmd = f'omarchy-launch-or-focus {app.wm_class} "uwsm-app -- {app.executable}"'

        unbind_line = f"unbind = {key_pattern}"
        bindd_line = f"bindd = {key_pattern}, {app.name}, exec, {cmd}"

        # Read existing config
        content = ""
        if USER_BINDINGS.exists():
            content = USER_BINDINGS.read_text()

        lines = content.split('\n')
        new_lines = []
        has_section = False
        has_unbind = False
        in_managed_section = False
        managed_markers = {CONFIG_MARKER, "## Config Cooker"}

        for line in lines:
            stripped = line.strip()

            # Track if we're in a managed section
            if stripped in managed_markers:
                in_managed_section = True
                # Use the new marker, skip old ones
                if stripped == CONFIG_MARKER:
                    has_section = True
                    new_lines.append(line)
                elif not has_section:
                    # Replace old marker with new one
                    has_section = True
                    new_lines.append(CONFIG_MARKER)
                continue

            # Check for unbind for this key (anywhere in file)
            if stripped == unbind_line or stripped.replace(" ", "") == unbind_line.replace(" ", ""):
                has_unbind = True
                new_lines.append(line)
                continue

            # Skip old bindings for this app in managed sections
            if in_managed_section:
                if app.name and f", {app.name}," in line:
                    continue
                if app.wm_class and app.wm_class in line:
                    continue
                # Skip old unbinds for this key in managed section
                if f"unbind" in line.lower() and key_pattern.replace(" ", "") in line.replace(" ", ""):
                    continue

            new_lines.append(line)

        # Add section if needed
        if not has_section:
            if new_lines and new_lines[-1].strip():
                new_lines.append("")
            new_lines.append(CONFIG_MARKER)

        # Add unbind only if not already present
        if not has_unbind:
            new_lines.append(unbind_line)

        # Add the binding
        new_lines.append(bindd_line)

        # Clean up multiple blank lines
        final_lines = []
        prev_blank = False
        for line in new_lines:
            is_blank = not line.strip()
            if is_blank and prev_blank:
                continue
            final_lines.append(line)
            prev_blank = is_blank

        # Write back
        USER_BINDINGS.parent.mkdir(parents=True, exist_ok=True)
        USER_BINDINGS.write_text('\n'.join(final_lines))
        self.reload()

    def remove_binding(self, app_name):
        """Remove binding from managed sections."""
        if not USER_BINDINGS.exists():
            return

        # First find the key combo for this app so we can remove its unbind too
        binding = self.name_bindings.get(app_name.lower())
        key_pattern = None
        if binding:
            key_pattern = f"{binding.hypr_modifiers}, {binding.key}"

        content = USER_BINDINGS.read_text()
        lines = content.split('\n')
        new_lines = []
        in_managed_section = False
        managed_markers = {CONFIG_MARKER, "## Config Cooker"}

        for line in lines:
            stripped = line.strip()

            if stripped in managed_markers:
                in_managed_section = True
                new_lines.append(line)
                continue

            if in_managed_section:
                # Skip bindd lines for this app
                if f", {app_name}," in line:
                    continue
                # Skip unbind lines for this app's key
                if key_pattern and "unbind" in line.lower() and key_pattern.replace(" ", "") in line.replace(" ", ""):
                    continue

            new_lines.append(line)

        USER_BINDINGS.write_text('\n'.join(new_lines))
        self.reload()


def download_icon(url, name, callback):
    """Download icon in background thread."""
    def do_download():
        try:
            ICONS_DIR.mkdir(parents=True, exist_ok=True)

            # Determine extension from URL
            ext = ".png"
            if ".svg" in url.lower():
                ext = ".svg"
            elif ".jpg" in url.lower() or ".jpeg" in url.lower():
                ext = ".jpg"

            icon_path = ICONS_DIR / f"{name}{ext}"

            # Download
            req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0'})
            with urllib.request.urlopen(req, timeout=10) as response:
                icon_path.write_bytes(response.read())

            GLib.idle_add(callback, str(icon_path), None)
        except Exception as e:
            GLib.idle_add(callback, None, str(e))

    thread = threading.Thread(target=do_download)
    thread.daemon = True
    thread.start()


def create_webapp_desktop(name, url, icon_path=None):
    """Create a .desktop file for a webapp."""
    DESKTOP_DIR.mkdir(parents=True, exist_ok=True)

    # Sanitize name for filename
    safe_name = re.sub(r'[^\w\s-]', '', name).strip()
    desktop_path = DESKTOP_DIR / f"{safe_name}.desktop"

    icon_line = f"Icon={icon_path}" if icon_path else "Icon=web-browser"

    content = f"""[Desktop Entry]
Version=1.0
Name={name}
Comment={name} webapp
Exec=omarchy-launch-webapp {url}
Terminal=false
Type=Application
{icon_line}
StartupNotify=true
"""

    desktop_path.write_text(content)
    return safe_name, desktop_path


class KeyCaptureDialog(Adw.Dialog):
    """Dialog for capturing keyboard input."""

    def __init__(self, app_name, on_capture, on_cancel):
        super().__init__()
        self.app_name = app_name
        self.on_capture = on_capture
        self.on_cancel = on_cancel

        self.set_title("Press Keys")
        self.set_content_width(420)
        self.set_content_height(220)

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=16)
        box.set_margin_top(24)
        box.set_margin_bottom(24)
        box.set_margin_start(24)
        box.set_margin_end(24)

        # Instruction
        self.instruction = Gtk.Label()
        self.instruction.set_markup(f"<big>Bind <b>{app_name}</b></big>")
        box.append(self.instruction)

        # Key display
        self.key_display = Gtk.Label()
        self.key_display.set_markup("<span size='xx-large' weight='bold'>SUPER + ...</span>")
        self.key_display.add_css_class("key-display")
        box.append(self.key_display)

        # Hint
        hint = Gtk.Label()
        hint.set_markup("<small>Hold modifiers (ALT, CTRL, SHIFT) then press a key.\nSUPER is always included. Press ESC to cancel.</small>")
        hint.add_css_class("dim-label")
        hint.set_justify(Gtk.Justification.CENTER)
        box.append(hint)

        self.set_child(box)

        key_controller = Gtk.EventControllerKey()
        key_controller.connect("key-pressed", self._on_key_pressed)
        self.add_controller(key_controller)

    def _on_key_pressed(self, controller, keyval, keycode, state):
        key_name = Gdk.keyval_name(keyval)

        if key_name == "Escape":
            self.on_cancel()
            self.close()
            return True

        # Ignore pure modifier presses
        if key_name in ("Super_L", "Super_R", "Control_L", "Control_R",
                        "Alt_L", "Alt_R", "Shift_L", "Shift_R", "Meta_L", "Meta_R"):
            mods = self._get_modifiers(state)
            display_mods = ["SUPER"] + [m for m in mods if m != "SUPER"]
            self.key_display.set_markup(f"<span size='xx-large' weight='bold'>{' + '.join(display_mods)} + ...</span>")
            return True

        # Get modifiers (always include SUPER)
        modifiers = self._get_modifiers(state)
        if "SUPER" not in modifiers:
            modifiers = ["SUPER"] + modifiers

        # Normalize key
        key = key_name.upper()

        # Show captured combo
        combo = " + ".join(modifiers + [key])
        self.key_display.set_markup(f"<span size='xx-large' weight='bold' color='#69db7c'>{combo}</span>")

        GLib.timeout_add(300, lambda: self._finish_capture(modifiers, key))
        return True

    def _get_modifiers(self, state):
        modifiers = []
        if state & Gdk.ModifierType.SUPER_MASK or state & Gdk.ModifierType.META_MASK:
            modifiers.append("SUPER")
        if state & Gdk.ModifierType.ALT_MASK:
            modifiers.append("ALT")
        if state & Gdk.ModifierType.CONTROL_MASK:
            modifiers.append("CTRL")
        if state & Gdk.ModifierType.SHIFT_MASK:
            modifiers.append("SHIFT")
        return modifiers

    def _finish_capture(self, modifiers, key):
        self.on_capture(modifiers, key)
        self.close()
        return False


class AddWebappDialog(Adw.Dialog):
    """Dialog for adding a new webapp."""

    def __init__(self, on_create):
        super().__init__()
        self.on_create = on_create

        self.set_title("Add Webapp")
        self.set_content_width(450)
        self.set_content_height(320)

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=16)
        box.set_margin_top(24)
        box.set_margin_bottom(24)
        box.set_margin_start(24)
        box.set_margin_end(24)

        # URL entry
        url_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        url_label = Gtk.Label(label="URL")
        url_label.set_xalign(0)
        url_label.add_css_class("dim-label")
        url_box.append(url_label)

        self.url_entry = Gtk.Entry()
        self.url_entry.set_placeholder_text("https://app.slack.com/...")
        url_box.append(self.url_entry)
        box.append(url_box)

        # Name entry
        name_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        name_label = Gtk.Label(label="Name")
        name_label.set_xalign(0)
        name_label.add_css_class("dim-label")
        name_box.append(name_label)

        self.name_entry = Gtk.Entry()
        self.name_entry.set_placeholder_text("Slack")
        name_box.append(self.name_entry)
        box.append(name_box)

        # Icon URL entry (optional)
        icon_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        icon_label = Gtk.Label(label="Icon URL (optional)")
        icon_label.set_xalign(0)
        icon_label.add_css_class("dim-label")
        icon_box.append(icon_label)

        self.icon_entry = Gtk.Entry()
        self.icon_entry.set_placeholder_text("https://example.com/icon.png")
        icon_box.append(self.icon_entry)
        box.append(icon_box)

        # Buttons
        button_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        button_box.set_halign(Gtk.Align.END)
        button_box.set_margin_top(8)

        cancel_btn = Gtk.Button(label="Cancel")
        cancel_btn.connect("clicked", lambda b: self.close())
        button_box.append(cancel_btn)

        self.create_btn = Gtk.Button(label="Create Webapp")
        self.create_btn.add_css_class("suggested-action")
        self.create_btn.connect("clicked", self._on_create_clicked)
        button_box.append(self.create_btn)

        box.append(button_box)
        self.set_child(box)

    def _on_create_clicked(self, button):
        url = self.url_entry.get_text().strip()
        name = self.name_entry.get_text().strip()
        icon_url = self.icon_entry.get_text().strip()

        if not url or not name:
            return

        self.on_create(name, url, icon_url if icon_url else None)
        self.close()


class AppRow(Gtk.Box):
    """A row displaying an app with its keybinding."""

    def __init__(self, app_info, binding, on_bind_click, on_unbind_click):
        super().__init__(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        self.app_info = app_info
        self.binding = binding
        self.on_bind_click = on_bind_click
        self.on_unbind_click = on_unbind_click

        self.set_margin_top(6)
        self.set_margin_bottom(6)
        self.set_margin_start(12)
        self.set_margin_end(12)
        self.add_css_class("app-row")

        # App icon
        icon_image = Gtk.Image()
        icon_image.set_pixel_size(32)
        if app_info.icon:
            icon_image.set_from_gicon(app_info.icon)
        else:
            icon_image.set_from_icon_name("application-x-executable")
        self.append(icon_image)

        # App name
        name_label = Gtk.Label(label=app_info.name)
        name_label.set_xalign(0)
        name_label.set_hexpand(True)
        name_label.add_css_class("app-name")
        self.append(name_label)

        # Keybind button
        self.bind_button = Gtk.Button()
        self.bind_button.add_css_class("keybind-button")
        self.bind_button.connect("clicked", self._on_bind_clicked)
        self._update_button()
        self.append(self.bind_button)

        # Unbind button (after keybind)
        self.unbind_button = Gtk.Button()
        self.unbind_button.set_icon_name("edit-delete-symbolic")
        self.unbind_button.add_css_class("flat")
        self.unbind_button.connect("clicked", self._on_unbind_clicked)
        self.unbind_button.set_visible(binding is not None)
        self.unbind_button.set_tooltip_text("Remove keybinding")
        self.append(self.unbind_button)

    def _update_button(self):
        if self.binding:
            self.bind_button.set_label(self.binding.keybind_str)
            self.bind_button.remove_css_class("dim-label")
            self.bind_button.add_css_class("bound")
        else:
            self.bind_button.set_label("Click to bind")
            self.bind_button.add_css_class("dim-label")
            self.bind_button.remove_css_class("bound")

    def _on_bind_clicked(self, button):
        self.on_bind_click(self.app_info)

    def _on_unbind_clicked(self, button):
        self.on_unbind_click(self.app_info)

    def update_binding(self, binding):
        self.binding = binding
        self._update_button()
        self.unbind_button.set_visible(binding is not None)


class HyprBindrWindow(Adw.ApplicationWindow):
    """Main application window."""

    def __init__(self, app):
        super().__init__(application=app)
        self.set_title("HyprBindr")
        self.set_default_size(760, 600)
        self.set_resizable(False)

        self.bindings_manager = BindingsManager()
        self.apps = self._load_apps()
        self.app_rows = {}

        self._setup_ui()
        self._load_css()

    def _load_apps(self):
        apps = []
        for gio_app in Gio.AppInfo.get_all():
            if gio_app.should_show():
                app_info = AppInfo(gio_app=gio_app)
                if app_info.name and app_info.app_id:
                    apps.append(app_info)
        apps.sort(key=lambda a: a.name.lower())
        return apps

    def _setup_ui(self):
        # Main stack to switch between UI and Config views
        self.main_stack = Gtk.Stack()
        self.main_stack.set_transition_type(Gtk.StackTransitionType.CROSSFADE)

        # === UI View ===
        ui_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)

        # Header bar
        header = Adw.HeaderBar()
        header.set_show_end_title_buttons(False)
        header.set_show_start_title_buttons(False)

        # View stack for tabs
        self.stack = Adw.ViewStack()
        self.stack.set_vexpand(True)

        # Tab 1: All Apps
        all_apps_page = self._create_all_apps_page()
        self.stack.add_titled(all_apps_page, "all", "All Apps")
        self.stack.get_page(all_apps_page).set_icon_name("view-app-grid-symbolic")

        # Tab 2: Bound
        bound_page = self._create_bound_page()
        self.stack.add_titled(bound_page, "bound", "Bound")
        self.stack.get_page(bound_page).set_icon_name("input-keyboard-symbolic")

        # Tab 3: Add Webapp
        webapp_page = self._create_webapp_page()
        self.stack.add_titled(webapp_page, "webapp", "Add Webapp")
        self.stack.get_page(webapp_page).set_icon_name("web-browser-symbolic")

        # View switcher
        switcher = Adw.ViewSwitcher()
        switcher.set_stack(self.stack)
        switcher.set_policy(Adw.ViewSwitcherPolicy.WIDE)
        header.set_title_widget(switcher)

        ui_box.append(header)
        ui_box.append(self.stack)

        # Bottom button bar for UI view
        button_bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        button_bar.set_margin_top(12)
        button_bar.set_margin_bottom(12)
        button_bar.set_margin_start(12)
        button_bar.set_margin_end(12)
        button_bar.set_halign(Gtk.Align.CENTER)

        # Show Config button
        show_config_btn = Gtk.Button(label="Show Config")
        show_config_btn.set_tooltip_text("View and edit config file")
        show_config_btn.connect("clicked", self._on_show_config_clicked)
        button_bar.append(show_config_btn)

        # Save Config button
        save_btn = Gtk.Button(label="Save Config")
        save_btn.add_css_class("suggested-action")
        save_btn.set_tooltip_text("Apply keybindings (reload Hyprland)")
        save_btn.connect("clicked", self._on_save_config_clicked)
        button_bar.append(save_btn)

        ui_box.append(button_bar)
        self.main_stack.add_named(ui_box, "ui")

        # === Config View ===
        config_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)

        # Config header
        config_header = Adw.HeaderBar()
        config_header.set_show_end_title_buttons(False)
        config_header.set_show_start_title_buttons(False)
        config_title = Gtk.Label(label="Config Editor")
        config_title.add_css_class("title")
        config_header.set_title_widget(config_title)
        config_box.append(config_header)

        # Text editor
        scrolled = Gtk.ScrolledWindow()
        scrolled.set_vexpand(True)
        scrolled.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)

        self.config_text = Gtk.TextView()
        self.config_text.set_monospace(True)
        self.config_text.set_left_margin(12)
        self.config_text.set_right_margin(12)
        self.config_text.set_top_margin(12)
        self.config_text.set_bottom_margin(12)
        self.config_text.add_css_class("config-editor")
        scrolled.set_child(self.config_text)
        config_box.append(scrolled)

        # Config button bar
        config_button_bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        config_button_bar.set_margin_top(12)
        config_button_bar.set_margin_bottom(12)
        config_button_bar.set_margin_start(12)
        config_button_bar.set_margin_end(12)
        config_button_bar.set_halign(Gtk.Align.CENTER)

        # Back button
        back_btn = Gtk.Button(label="Back to UI")
        back_btn.connect("clicked", self._on_back_to_ui_clicked)
        config_button_bar.append(back_btn)

        # Save button
        save_config_btn = Gtk.Button(label="Save Config")
        save_config_btn.add_css_class("suggested-action")
        save_config_btn.connect("clicked", self._on_save_config_text_clicked)
        config_button_bar.append(save_config_btn)

        config_box.append(config_button_bar)
        self.main_stack.add_named(config_box, "config")

        # Toast overlay
        self.toast_overlay = Adw.ToastOverlay()
        self.toast_overlay.set_child(self.main_stack)
        self.set_content(self.toast_overlay)

        # Update bound count
        self._update_bound_count()

    def _on_show_config_clicked(self, button):
        # Load config file content
        content = ""
        if USER_BINDINGS.exists():
            content = USER_BINDINGS.read_text()
        self.config_text.get_buffer().set_text(content)
        self.main_stack.set_visible_child_name("config")

    def _on_back_to_ui_clicked(self, button):
        # Reload bindings in case config was edited
        self.bindings_manager.reload()
        self._refresh_all_apps_list()
        self._refresh_bound_list()
        self.main_stack.set_visible_child_name("ui")

    def _on_save_config_text_clicked(self, button):
        # Save text content to file
        buffer = self.config_text.get_buffer()
        start, end = buffer.get_bounds()
        content = buffer.get_text(start, end, False)

        USER_BINDINGS.parent.mkdir(parents=True, exist_ok=True)
        USER_BINDINGS.write_text(content)

        # Reload Hyprland
        try:
            subprocess.run(["hyprctl", "reload"], check=True)
            toast = Adw.Toast.new("Config saved and applied!")
            toast.set_timeout(2)
            self.toast_overlay.add_toast(toast)
        except subprocess.CalledProcessError:
            toast = Adw.Toast.new("Saved, but failed to reload Hyprland")
            toast.set_timeout(3)
            self.toast_overlay.add_toast(toast)

        # Reload bindings
        self.bindings_manager.reload()

    def _create_all_apps_page(self):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)

        # Search and sort bar
        search_box = Gtk.Box(spacing=8)
        search_box.set_margin_top(12)
        search_box.set_margin_bottom(8)
        search_box.set_margin_start(12)
        search_box.set_margin_end(12)

        self.search_entry = Gtk.SearchEntry()
        self.search_entry.set_placeholder_text("Search apps...")
        self.search_entry.set_hexpand(True)
        self.search_entry.connect("search-changed", self._on_search_changed)
        search_box.append(self.search_entry)

        # Sort toggle button
        self.sort_bound_first = False
        self.sort_btn = Gtk.Button()
        self.sort_btn.set_icon_name("view-sort-ascending-symbolic")
        self.sort_btn.set_tooltip_text("Sort: Bound first")
        self.sort_btn.connect("clicked", self._on_sort_clicked)
        search_box.append(self.sort_btn)

        box.append(search_box)

        # App list
        scrolled = Gtk.ScrolledWindow()
        scrolled.set_vexpand(True)
        scrolled.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)

        self.all_apps_list = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)

        for app_info in self.apps:
            binding = self.bindings_manager.get_binding_for_app(app_info.app_id, app_info.name)
            row = AppRow(app_info, binding, self._on_bind_click, self._on_unbind_click)
            self.all_apps_list.append(row)
            self.app_rows[app_info.app_id] = row

        scrolled.set_child(self.all_apps_list)
        box.append(scrolled)
        return box

    def _on_sort_clicked(self, button):
        self.sort_bound_first = not self.sort_bound_first

        if self.sort_bound_first:
            self.sort_btn.set_tooltip_text("Sort: Alphabetical")
        else:
            self.sort_btn.set_tooltip_text("Sort: Bound first")

        self._refresh_all_apps_list()

    def _refresh_all_apps_list(self):
        # Clear list
        while child := self.all_apps_list.get_first_child():
            self.all_apps_list.remove(child)

        self.app_rows.clear()

        # Sort apps
        if self.sort_bound_first:
            # Bound first, then unbound, each group alphabetical
            bound = []
            unbound = []
            for app_info in self.apps:
                binding = self.bindings_manager.get_binding_for_app(app_info.app_id, app_info.name)
                if binding:
                    bound.append((app_info, binding))
                else:
                    unbound.append((app_info, None))
            sorted_apps = bound + unbound
        else:
            sorted_apps = [(app, self.bindings_manager.get_binding_for_app(app.app_id, app.name)) for app in self.apps]

        # Rebuild list
        for app_info, binding in sorted_apps:
            row = AppRow(app_info, binding, self._on_bind_click, self._on_unbind_click)
            self.all_apps_list.append(row)
            self.app_rows[app_info.app_id] = row

        # Reapply search filter
        self._on_search_changed(self.search_entry)

    def _create_bound_page(self):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)

        scrolled = Gtk.ScrolledWindow()
        scrolled.set_vexpand(True)
        scrolled.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)

        self.bound_list = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        scrolled.set_child(self.bound_list)
        box.append(scrolled)

        # Empty state
        self.empty_state = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        self.empty_state.set_valign(Gtk.Align.CENTER)
        self.empty_state.set_vexpand(True)
        self.empty_state.set_margin_top(60)

        empty_icon = Gtk.Image.new_from_icon_name("input-keyboard-symbolic")
        empty_icon.set_pixel_size(48)
        empty_icon.add_css_class("dim-label")
        self.empty_state.append(empty_icon)

        empty_label = Gtk.Label(label="No keybinds yet")
        empty_label.add_css_class("dim-label")
        self.empty_state.append(empty_label)

        self._refresh_bound_list()
        return box

    def _create_webapp_page(self):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=16)
        box.set_margin_top(24)
        box.set_margin_bottom(24)
        box.set_margin_start(24)
        box.set_margin_end(24)

        # URL entry
        url_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        url_label = Gtk.Label(label="URL")
        url_label.set_xalign(0)
        url_label.add_css_class("dim-label")
        url_box.append(url_label)

        self.webapp_url_entry = Gtk.Entry()
        self.webapp_url_entry.set_placeholder_text("https://app.slack.com/...")
        url_box.append(self.webapp_url_entry)
        box.append(url_box)

        # Name entry
        name_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        name_label = Gtk.Label(label="Name")
        name_label.set_xalign(0)
        name_label.add_css_class("dim-label")
        name_box.append(name_label)

        self.webapp_name_entry = Gtk.Entry()
        self.webapp_name_entry.set_placeholder_text("Slack")
        name_box.append(self.webapp_name_entry)
        box.append(name_box)

        # Icon URL entry (optional)
        icon_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        icon_label = Gtk.Label(label="Icon URL (optional)")
        icon_label.set_xalign(0)
        icon_label.add_css_class("dim-label")
        icon_box.append(icon_label)

        self.webapp_icon_entry = Gtk.Entry()
        self.webapp_icon_entry.set_placeholder_text("https://example.com/icon.png")
        icon_box.append(self.webapp_icon_entry)
        box.append(icon_box)

        # Create button
        create_btn = Gtk.Button(label="Create Webapp")
        create_btn.add_css_class("suggested-action")
        create_btn.set_halign(Gtk.Align.END)
        create_btn.set_margin_top(8)
        create_btn.connect("clicked", self._on_create_webapp_clicked)
        box.append(create_btn)

        return box

    def _on_create_webapp_clicked(self, button):
        url = self.webapp_url_entry.get_text().strip()
        name = self.webapp_name_entry.get_text().strip()
        icon_url = self.webapp_icon_entry.get_text().strip()

        if not url or not name:
            toast = Adw.Toast.new("Please enter both URL and name")
            toast.set_timeout(2)
            self.toast_overlay.add_toast(toast)
            return

        self._on_webapp_created(name, url, icon_url if icon_url else None)

        # Clear fields
        self.webapp_url_entry.set_text("")
        self.webapp_name_entry.set_text("")
        self.webapp_icon_entry.set_text("")

        # Switch to All Apps tab
        self.stack.set_visible_child_name("all")

    def _refresh_bound_list(self):
        # Clear
        while child := self.bound_list.get_first_child():
            self.bound_list.remove(child)

        # Get all user bindings
        bindings = list(self.bindings_manager.user_bindings.values())
        bindings.sort(key=lambda b: b.app_name.lower())

        if bindings:
            self.empty_state.set_visible(False)
            if self.empty_state.get_parent():
                self.empty_state.get_parent().remove(self.empty_state)

            for binding in bindings:
                row = self._create_bound_row(binding)
                self.bound_list.append(row)
        else:
            if not self.empty_state.get_parent():
                self.bound_list.append(self.empty_state)
            self.empty_state.set_visible(True)

        self._update_bound_count()

    def _create_bound_row(self, binding):
        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        row.set_margin_top(6)
        row.set_margin_bottom(6)
        row.set_margin_start(12)
        row.set_margin_end(12)
        row.add_css_class("app-row")

        # Icon - look up from apps list
        icon_image = Gtk.Image()
        icon_image.set_pixel_size(32)
        app_icon = None
        for app in self.apps:
            if app.name.lower() == binding.app_name.lower():
                app_icon = app.icon
                break
        if app_icon:
            icon_image.set_from_gicon(app_icon)
        else:
            icon_image.set_from_icon_name("application-x-executable")
        row.append(icon_image)

        # Name
        name = Gtk.Label(label=binding.app_name)
        name.set_xalign(0)
        name.set_hexpand(True)
        name.add_css_class("app-name")
        row.append(name)

        # Keybind
        keybind = Gtk.Label(label=binding.keybind_str)
        keybind.add_css_class("keybind-label")
        row.append(keybind)

        # Remove button (after keybind)
        remove_btn = Gtk.Button()
        remove_btn.set_icon_name("edit-delete-symbolic")
        remove_btn.add_css_class("flat")
        remove_btn.connect("clicked", lambda b: self._on_remove_binding(binding))
        row.append(remove_btn)

        return row

    def _update_bound_count(self):
        count = len(self.bindings_manager.user_bindings)
        bound_child = self.stack.get_child_by_name("bound")
        if bound_child:
            page = self.stack.get_page(bound_child)
            page.set_title(f"Bound ({count})" if count else "Bound")

    def _on_search_changed(self, entry):
        text = entry.get_text().lower()
        for app_id, row in self.app_rows.items():
            visible = not text or text in row.app_info.name.lower()
            row.set_visible(visible)

    def _on_bind_click(self, app_info):
        dialog = KeyCaptureDialog(
            app_info.name,
            lambda mods, key: self._on_key_captured(app_info, mods, key),
            lambda: None
        )
        dialog.present(self)

    def _on_key_captured(self, app_info, modifiers, key):
        conflict = self.bindings_manager.check_conflict(modifiers, key)

        if conflict and conflict.app_name.lower() != app_info.name.lower():
            self._show_conflict_dialog(app_info, modifiers, key, conflict)
        else:
            self._save_binding(app_info, modifiers, key)

    def _show_conflict_dialog(self, app_info, modifiers, key, conflict):
        keybind_str = " + ".join(modifiers + [key])
        source = " (system)" if conflict.source == "system" else ""

        dialog = Adw.AlertDialog()
        dialog.set_heading("Keybind Conflict")
        dialog.set_body(f"{keybind_str} is bound to {conflict.app_name}{source}.\n\nReplace?")
        dialog.add_response("cancel", "Cancel")
        dialog.add_response("replace", "Replace")
        dialog.set_response_appearance("replace", Adw.ResponseAppearance.DESTRUCTIVE)
        dialog.set_default_response("cancel")
        dialog.connect("response", lambda d, r: self._save_binding(app_info, modifiers, key) if r == "replace" else None)
        dialog.present(self)

    def _save_binding(self, app_info, modifiers, key):
        self.bindings_manager.save_binding(app_info, modifiers, key)

        # Update UI
        if app_info.app_id in self.app_rows:
            binding = self.bindings_manager.get_binding_for_app(app_info.app_id, app_info.name)
            self.app_rows[app_info.app_id].update_binding(binding)

        self._refresh_bound_list()

        keybind_str = " + ".join(modifiers + [key])
        toast = Adw.Toast.new(f"Bound {app_info.name} to {keybind_str}")
        toast.set_timeout(2)
        self.toast_overlay.add_toast(toast)

    def _on_unbind_click(self, app_info):
        dialog = Adw.AlertDialog()
        dialog.set_heading("Remove Keybinding")
        dialog.set_body(f"Remove keybinding for {app_info.name}?")
        dialog.add_response("cancel", "Cancel")
        dialog.add_response("remove", "Remove")
        dialog.set_response_appearance("remove", Adw.ResponseAppearance.DESTRUCTIVE)
        dialog.connect("response", lambda d, r: self._do_unbind(app_info) if r == "remove" else None)
        dialog.present(self)

    def _do_unbind(self, app_info):
        self.bindings_manager.remove_binding(app_info.name)

        if app_info.app_id in self.app_rows:
            self.app_rows[app_info.app_id].update_binding(None)

        self._refresh_bound_list()

        toast = Adw.Toast.new(f"Removed keybinding for {app_info.name}")
        toast.set_timeout(2)
        self.toast_overlay.add_toast(toast)

    def _on_remove_binding(self, binding):
        self.bindings_manager.remove_binding(binding.app_name)

        # Update app row if exists
        for app_id, row in self.app_rows.items():
            if row.app_info.name.lower() == binding.app_name.lower():
                row.update_binding(None)
                break

        self._refresh_bound_list()

        toast = Adw.Toast.new(f"Removed {binding.app_name}")
        toast.set_timeout(2)
        self.toast_overlay.add_toast(toast)

    def _on_save_config_clicked(self, button):
        try:
            subprocess.run(["hyprctl", "reload"], check=True)
            toast = Adw.Toast.new("Config saved! Keybindings applied.")
            toast.set_timeout(2)
            self.toast_overlay.add_toast(toast)
        except subprocess.CalledProcessError:
            toast = Adw.Toast.new("Failed to reload Hyprland config")
            toast.set_timeout(3)
            self.toast_overlay.add_toast(toast)

    def _on_webapp_created(self, name, url, icon_url):
        def finish_creation(icon_path=None):
            # Create desktop file
            app_id, desktop_path = create_webapp_desktop(name, url, icon_path)

            # Refresh app list
            self.apps = self._load_apps()

            # Rebuild UI (simple approach)
            while child := self.all_apps_list.get_first_child():
                self.all_apps_list.remove(child)

            self.app_rows.clear()
            for app_info in self.apps:
                binding = self.bindings_manager.get_binding_for_app(app_info.app_id, app_info.name)
                row = AppRow(app_info, binding, self._on_bind_click, self._on_unbind_click)
                self.all_apps_list.append(row)
                self.app_rows[app_info.app_id] = row

            toast = Adw.Toast.new(f"Created {name} webapp")
            toast.set_timeout(2)
            self.toast_overlay.add_toast(toast)

            # Prompt to bind
            for app_info in self.apps:
                if app_info.name == name:
                    GLib.timeout_add(500, lambda: self._on_bind_click(app_info) or False)
                    break

        if icon_url:
            def on_icon_downloaded(icon_path, error):
                if error:
                    toast = Adw.Toast.new(f"Icon download failed: {error}")
                    self.toast_overlay.add_toast(toast)
                finish_creation(icon_path)

            download_icon(icon_url, name, on_icon_downloaded)
        else:
            finish_creation()

    def _load_css(self):
        css = """
        .app-row {
            padding: 8px 12px;
            border-radius: 8px;
            margin: 2px 6px;
        }

        .app-row:hover {
            background: alpha(@accent_color, 0.08);
        }

        .app-name {
            font-weight: 500;
        }

        .keybind-button {
            min-width: 180px;
            padding: 4px 14px;
            border-radius: 6px;
            font-weight: 600;
            font-family: monospace;
            font-size: 12px;
        }

        .keybind-button.bound {
            background: @accent_bg_color;
            color: @accent_fg_color;
        }

        .keybind-label {
            min-width: 180px;
            font-family: monospace;
            font-weight: 600;
            font-size: 12px;
            padding: 4px 12px;
            border-radius: 6px;
            background: alpha(@accent_color, 0.15);
        }

        .key-display {
            padding: 16px;
        }

        .config-editor {
            font-size: 11px;
        }
        """

        provider = Gtk.CssProvider()
        provider.load_from_data(css.encode())
        Gtk.StyleContext.add_provider_for_display(
            Gdk.Display.get_default(),
            provider,
            Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
        )


class HyprBindrApp(Adw.Application):
    def __init__(self):
        super().__init__(
            application_id="org.omarchy.hyprkeybindr",
            flags=Gio.ApplicationFlags.FLAGS_NONE
        )

    def do_activate(self):
        win = self.props.active_window
        if not win:
            win = HyprBindrWindow(self)
        win.present()


def main():
    app = HyprBindrApp()
    return app.run(None)


if __name__ == "__main__":
    main()

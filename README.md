# HyprBindr

Visual keybinding manager for [Omarchy](https://github.com/omarchy/omarchy). Bind applications to keyboard shortcuts like changing keybinds in a video game settings menu.

![GTK4/Libadwaita](https://img.shields.io/badge/GTK4-Libadwaita-blue)
![Python](https://img.shields.io/badge/Python-3.10+-green)
![Omarchy](https://img.shields.io/badge/Omarchy-Hyprland-purple)

<!-- Screenshots go here -->

## Features

- **All Apps tab**: Shows every installed application with icons
- **Bound Apps tab**: Shows only apps with custom keybinds
- **Search**: Filter apps by name
- **Conflict detection**: Warns if a keybind is already in use
- **System shortcut awareness**: Knows about Omarchy's default bindings
- **Webapp support**: Add webapps with custom icons

## Installation

Requires [Omarchy](https://github.com/omarchy/omarchy) (Arch Linux + Hyprland).

```bash
git clone https://github.com/yourusername/hyprbindr.git
cd hyprbindr
./install.sh
```

Or manually:
```bash
chmod +x hyprbindr.py
ln -s $(pwd)/hyprbindr.py ~/.local/bin/hyprbindr
cp hyprbindr.desktop ~/.local/share/applications/
```

## Dependencies

All included with Omarchy. If installing separately:

- Python 3.10+
- GTK4
- libadwaita
- PyGObject

## Usage

1. Launch HyprBindr from your app launcher or run `hyprbindr`
2. Find an app in the "All Apps" tab
3. Click the keybind button (shows "Click to bind" if not bound)
4. Press your desired key combination (SUPER key required)
5. Done! The keybind is saved to `~/.config/hypr/bindings.conf`

## How it works

Bindings are written to `~/.config/hypr/bindings.conf`:

```bash
unbind = SUPER, T
bindd = SUPER, T, Telegram, exec, omarchy-launch-or-focus ^org.telegram.desktop$ uwsm-app -- Telegram
```

Key points:
- Uses `bindd` (with description) so bindings show up in Omarchy's shortcut menu
- Always `unbind` before `bindd` to prevent conflicts
- Uses `omarchy-launch-or-focus` for proper window management
- Never touches your existing Hyprland config

## Files

- `hyprbindr.py` - Main application
- `hyprbindr.desktop` - Desktop entry
- `wow-theme.css` - Optional WoW-inspired theme
- `install.sh` - Installation script

## License

MIT

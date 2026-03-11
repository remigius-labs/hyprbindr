#!/bin/bash
# Install HyprBindr

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

# Create symlink to bin
mkdir -p ~/.local/bin
ln -sf "$SCRIPT_DIR/hyprbindr.py" ~/.local/bin/hyprbindr
chmod +x "$SCRIPT_DIR/hyprbindr.py"

# Install desktop entry
mkdir -p ~/.local/share/applications
cp "$SCRIPT_DIR/hyprbindr.desktop" ~/.local/share/applications/

echo "HyprBindr installed!"
echo "Run 'hyprbindr' or find it in your app launcher."

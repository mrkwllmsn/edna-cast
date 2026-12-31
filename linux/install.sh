#!/usr/bin/env bash
# Adds Edna to the desktop's app list, running from this folder. Needs nothing beyond a stock Ubuntu GNOME desktop
# with GStreamer's good, bad and ugly plugins.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
apps=${XDG_DATA_HOME:-$HOME/.local/share}/applications
mkdir -p "$apps"
cat > "$apps/com.retrovoxelgames.edna.desktop" <<D
[Desktop Entry]
Type=Application
Name=Edna
Comment=Cast a window, a screen or a video to the TV
Exec="$here/edna.py"
Icon=$here/edna.png
Categories=AudioVideo;
StartupWMClass=com.retrovoxelgames.edna
D
echo "Edna is in your app list."

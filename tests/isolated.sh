#!/bin/sh
# No inherited session, AT-SPI, Wayland, Xauthority, user settings or real desktop.
set -eu
bus=$1; xvfb=$2; shift 2
sandbox=$(mktemp -d)
trap 'rm -rf -- "$sandbox"' EXIT
unset DISPLAY WAYLAND_DISPLAY WAYLAND_SOCKET DBUS_SESSION_BUS_ADDRESS AT_SPI_BUS_ADDRESS XAUTHORITY QT_QPA_PLATFORMTHEME
export HOME="$sandbox" XDG_CONFIG_HOME="$sandbox/config" XDG_CACHE_HOME="$sandbox/cache" XDG_DATA_HOME="$sandbox/data"
export XDG_RUNTIME_DIR="$sandbox/run" QT_QPA_PLATFORM=xcb XDG_SESSION_TYPE=x11 XDG_CURRENT_DESKTOP=GXDE-W5-TEST
mkdir -m 700 "$XDG_RUNTIME_DIR"
"$bus" -- "$xvfb" -a -s '-screen 0 1024x768x24 -nolisten tcp' "$@"

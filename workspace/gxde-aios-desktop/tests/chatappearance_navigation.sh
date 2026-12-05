#!/bin/sh
set -eu
app=$1
export APPEARANCE_LOCALE=$2 APPEARANCE_LAYOUT=$3
result=$4
case "$APPEARANCE_LAYOUT" in narrow) screen=420x360 ;; normal) screen=1280x900 ;; *) exit 2 ;; esac
profile=$(mktemp -d)
trap 'rm -rf "$profile"' EXIT
unset WAYLAND_DISPLAY SESSION_MANAGER QT_QUICK_CONTROLS_STYLE QT_FONT_DPI
export HOME="$profile" XDG_RUNTIME_DIR="$profile/run" XDG_CONFIG_HOME="$profile/config" XDG_DATA_HOME="$profile/data"
export XDG_CACHE_HOME="$profile/cache" XDG_STATE_HOME="$profile/state" DSH_HOME="$profile/dsh" DSH_AGENTS_HOME="$profile/agents"
export QT_QPA_PLATFORM=xcb QT_QUICK_BACKEND=software QT_SCALE_FACTOR=1 QT_ACCESSIBILITY=1
export DSH_TELEMETRY_DISABLED=1 OTEL_SDK_DISABLED=true
mkdir -p -m 700 "$XDG_RUNTIME_DIR" "$result/first" "$result/reopen"
xvfb-run -a -s "-screen 0 ${screen}x24 -dpi 96 -nolisten tcp" dbus-run-session -- sh -eu -c '
    openbox --sm-disable >"$2/wm.log" 2>&1 & wm=$!
    trap "kill $wm 2>/dev/null || :" EXIT
    for n in $(seq 1 100); do
        xprop -root _NET_SUPPORTING_WM_CHECK | grep -q "window id #" && break
        sleep .05
    done
    xprop -root _NET_SUPPORTING_WM_CHECK | grep -q "window id #"
    # Xvfb centers the pointer over a menu row on the narrow screen.
    # Keep this keyboard-only journey free of hover changes as the menu scrolls.
    xdotool mousemove 1 1
    for phase in first reopen; do
        APPEARANCE_PHASE=$phase APPEARANCE_OUTPUT="$2/$phase" "$1"
    done
' sh "$app" "$result"

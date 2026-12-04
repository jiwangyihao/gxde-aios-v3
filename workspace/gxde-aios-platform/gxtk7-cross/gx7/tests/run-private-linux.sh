#!/usr/bin/env bash
# All X11 input in the consumer is confined to the Xvfb started here. Never
# inherit DISPLAY, a session bus, HOME or a window manager from the caller.
set -euo pipefail
umask 077

if [[ ${1:-} == --inside-dbus ]]; then
    shift
    [[ ${GX7_PRIVATE_DBUS:-} == 1 && -n ${GX7_PRIVATE_XVFB_PID:-} \
       && ${DISPLAY:-} == "${GX7_PRIVATE_DISPLAY:-}" && ${QT_QPA_PLATFORM:-} == xcb \
       && -f ${XDG_RUNTIME_DIR:-}/.gx7-private-display \
       && $(readlink "/proc/$GX7_PRIVATE_XVFB_PID/exe") == */Xvfb \
       && $(<"$XDG_RUNTIME_DIR/.gx7-private-display") == "$DISPLAY" ]] || {
        echo 'Refusing an unowned display in the private-session entry point.' >&2
        exit 2
    }
    wm_pid=
    consumer_pid=
    cleanup_inner() {
        status=$?
        trap - EXIT INT TERM
        [[ -z $consumer_pid ]] || kill "$consumer_pid" 2>/dev/null || true
        [[ -z $wm_pid ]] || kill "$wm_pid" 2>/dev/null || true
        [[ -z $consumer_pid ]] || wait "$consumer_pid" 2>/dev/null || true
        [[ -z $wm_pid ]] || wait "$wm_pid" 2>/dev/null || true
        exit "$status"
    }
    trap cleanup_inner EXIT
    trap 'exit 130' INT
    trap 'exit 143' TERM
    unset GX7_PRIVATE_WM
    if command -v openbox >/dev/null && command -v xdotool >/dev/null && command -v xprop >/dev/null; then
        openbox --sm-disable >"$XDG_RUNTIME_DIR/openbox.log" 2>&1 &
        wm_pid=$!
        ready=false
        for ((attempt = 0; attempt < 60; ++attempt)); do
            kill -0 "$wm_pid" 2>/dev/null || break
            if xprop -root _NET_SUPPORTING_WM_CHECK 2>/dev/null | grep -q 'window id # 0x'; then
                ready=true
                break
            fi
            sleep 0.05
        done
        if [[ $ready != true ]]; then
            cat "$XDG_RUNTIME_DIR/openbox.log" >&2
            echo 'Private Openbox failed to become ready; refusing a misleading WM pass.' >&2
            exit 1
        fi
        export GX7_PRIVATE_WM=openbox
    else
        echo 'Private WM/XTest tools absent: native move/resize/modal-blocking checks will be OS-unverified.' >&2
    fi
    "$@" &
    consumer_pid=$!
    set +e
    wait "$consumer_pid"
    status=$?
    consumer_pid=
    exit "$status"
fi

if [[ $# -eq 0 ]]; then
    echo 'Usage: bash run-private-linux.sh <gx7-installed-consumer> [--qml-root ROOT] [--mode MODE] [--evidence JSON]' >&2
    exit 2
fi
for dependency in Xvfb xauth dbus-run-session setsid; do
    command -v "$dependency" >/dev/null || { echo "Missing private-session dependency: $dependency" >&2; exit 2; }
done

runtime=$(mktemp -d "${TMPDIR:-/tmp}/gx7-private-session.XXXXXXXX")
xvfb_pid=
session_pid=
cleanup() {
    status=$?
    trap - EXIT INT TERM
    # The bus, WM and consumer have their own process group, never the caller's.
    [[ -z $session_pid ]] || kill -TERM -- "-$session_pid" 2>/dev/null || true
    [[ -z $session_pid ]] || wait "$session_pid" 2>/dev/null || true
    [[ -z $xvfb_pid ]] || kill "$xvfb_pid" 2>/dev/null || true
    [[ -z $xvfb_pid ]] || wait "$xvfb_pid" 2>/dev/null || true
    if ((status != 0)); then
        [[ ! -f $runtime/xvfb.log ]] || cat "$runtime/xvfb.log" >&2
        [[ ! -f $runtime/openbox.log ]] || cat "$runtime/openbox.log" >&2
    fi
    rm -rf -- "$runtime"
    exit "$status"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

unset DISPLAY WAYLAND_DISPLAY DBUS_SESSION_BUS_ADDRESS DBUS_SESSION_BUS_PID DBUS_STARTER_ADDRESS DBUS_STARTER_BUS_TYPE
unset QT_QPA_PLATFORMTHEME QT_STYLE_OVERRIDE QT_QUICK_CONTROLS_CONF QT_QUICK_CONTROLS_STYLE
unset QML_IMPORT_PATH QML2_IMPORT_PATH QT_QUICK_BACKEND QT_SCREEN_SCALE_FACTORS QT_AUTO_SCREEN_SCALE_FACTOR
export HOME="$runtime/home" XDG_RUNTIME_DIR="$runtime"
export XDG_CONFIG_HOME="$runtime/config" XDG_DATA_HOME="$runtime/data" XDG_CACHE_HOME="$runtime/cache"
export XAUTHORITY="$runtime/Xauthority" QML_DISK_CACHE_PATH="$runtime/cache/qml"
export DBUS_SYSTEM_BUS_ADDRESS="unix:path=$runtime/no-system-bus"
export QT_QPA_PLATFORM=xcb QT_SCALE_FACTOR=1 QSG_RHI_BACKEND=opengl LIBGL_ALWAYS_SOFTWARE=1
export XDG_SESSION_TYPE=x11 XDG_CURRENT_DESKTOP= LC_ALL=C
mkdir -p "$HOME" "$XDG_CONFIG_HOME" "$XDG_DATA_HOME" "$XDG_CACHE_HOME"
touch "$XAUTHORITY"
cookie=$(od -An -N16 -tx1 /dev/urandom | tr -d ' \n')
# Xvfb reads protocol/cookie entries independently of the display number. Add
# the allocated display for clients after -displayfd has selected a free slot.
xauth -f "$XAUTHORITY" add :0 MIT-MAGIC-COOKIE-1 "$cookie"
Xvfb -displayfd 3 -screen 0 1440x1000x24 -nolisten tcp -noreset -auth "$XAUTHORITY" \
    3>"$runtime/display" >"$runtime/xvfb.log" 2>&1 &
xvfb_pid=$!
for ((attempt = 0; attempt < 100; ++attempt)); do
    kill -0 "$xvfb_pid" 2>/dev/null || { echo 'Private Xvfb exited during startup.' >&2; exit 1; }
    [[ ! -s $runtime/display ]] || break
    sleep 0.05
done
[[ -s $runtime/display ]] || { echo 'Private Xvfb did not publish a display.' >&2; exit 1; }
read -r display_number <"$runtime/display"
[[ $display_number =~ ^[0-9]+$ ]] || { echo 'Invalid private display number.' >&2; exit 1; }
export DISPLAY=":$display_number" GX7_PRIVATE_DISPLAY=":$display_number" GX7_PRIVATE_XVFB_PID="$xvfb_pid"
printf '%s\n' "$DISPLAY" >"$runtime/.gx7-private-display"
xauth -f "$XAUTHORITY" add "$DISPLAY" MIT-MAGIC-COOKIE-1 "$cookie"
export GX7_PRIVATE_DBUS=1
setsid dbus-run-session -- bash "$0" --inside-dbus "$@" &
session_pid=$!
set +e
wait "$session_pid"
status=$?
session_pid=
exit "$status"

#!/bin/sh
set -eu
umask 077
ulimit -c 0

if [ "$#" -ne 7 ] && [ "$#" -ne 9 ]; then
    echo 'usage: private-session.sh CONSUMER_OR_APP GX_ROOT PARENT_ROOT PEER POINTER EVIDENCE_BASE MODE [GXTK7_SDK REJECTOR]' >&2
    exit 64
fi
mode=$7
case "$mode" in
    desktop-accept|desktop-reject|desktop-feedback-reject|desktop-feedback-cancel|desktop-feedback-unconfirmed) [ "$#" -eq 9 ] || exit 64 ;;
    idle-refused|begin-denied|cancel-denied|cancel-ok|deliver) [ "$#" -eq 7 ] || exit 64 ;;
    *) echo "unsupported F030 mode: $mode" >&2; exit 64 ;;
esac
mkdir -p -- "$6"
base=$(realpath -- "$6")
out=$(mktemp -d "$base/F030-$mode.XXXXXX")
printf 'F030 raw evidence: %s\n' "$out"
exec 4>&2
exec >>"$out/wrapper.log" 2>&1
child=
finish() {
    code=$?
    trap - EXIT HUP INT TERM
    printf '%s\n' "$code" > "$out/wrapper.exit-code"
    printf 'wrapper exitCode=%s\n' "$code"
    if [ "$code" -ne 0 ]; then
        printf 'F030 %s failed (%s); raw evidence: %s\n' "$mode" "$code" "$out" >&4
    fi
    exit "$code"
}
interrupt() {
    code=$1
    trap '' HUP INT TERM
    printf '%s\n' "$((code - 128))" > "$out/cancel.signal.tmp"
    mv -- "$out/cancel.signal.tmp" "$out/cancel.signal"
    if [ -n "$child" ]; then
        # Killing the outer bwrap first bypasses the supervisor's evidence cleanup.
        /usr/bin/python3 -I -S -B - "$child" "$out" "$$" <<'PY'
import os
from pathlib import Path
import select
import signal
import sys

pid = int(sys.argv[1])
try:
    descriptor = os.pidfd_open(pid)
except ProcessLookupError:
    sys.exit(0)
try:
    if pid == os.getpid() or select.select([descriptor], [], [], 0)[0]:
        sys.exit(0)
    try:
        parent = int(Path(f'/proc/{pid}/stat').read_text().rsplit(')', 1)[1].split()[1])
    except FileNotFoundError:
        sys.exit(0)
    if parent != int(sys.argv[3]):
        sys.exit('refusing cancellation fallback for a non-child PID')
    for seconds, number in ((45, signal.SIGTERM), (2, signal.SIGKILL)):
        if select.select([descriptor], [], [], seconds)[0]:
            break
        try:
            signal.pidfd_send_signal(descriptor, number)
        except ProcessLookupError:
            break
        message = f'cancellation grace expired: sent {signal.Signals(number).name} to bwrap PID {pid}\n'
        with (Path(sys.argv[2]) / 'cancel-fallback.log').open('a', encoding='utf-8') as stream:
            stream.write(message)
        print(message, end='', flush=True)
finally:
    os.close(descriptor)
PY
        wait "$child" || :
    fi
    exit "$code"
}
trap finish EXIT
trap 'interrupt 129' HUP
trap 'interrupt 130' INT
trap 'interrupt 143' TERM
printf 'mode=%s\nevidence=%s\n' "$mode" "$out"
printf 'argument=%s\n' "$@" > "$out/arguments.log"

consumer=$(realpath -e -- "$1")
gx=$(realpath -e -- "$2")
parent=$(realpath -e -- "$3")
peer=$(realpath -e -- "$4")
pointer=$(realpath -e -- "$5")
here=$(dirname "$(realpath -e -- "$0")")
arch=$(dpkg-architecture -qDEB_HOST_MULTIARCH)
entry=/probe/sandbox.py
guest=/probe/consumer
case "$mode" in desktop-*)
    entry=/probe/desktop.py
    guest=/install/bin/gxde-aios-desktop
    install=$(dirname "$(dirname "$consumer")")
    sdk=$(realpath -e -- "$8")
    rejector=$(realpath -e -- "$9")
    [ "$consumer" = "$install/bin/gxde-aios-desktop" ] && [ -d "$install/share" ] &&
        [ -f "$sdk/lib/qt6/qml/QtQuick/Controls/Gxde/qmldir" ] && [ -x "$rejector" ] || exit 66
    ;;
esac
for executable in "$consumer" "$gx/usr/bin/gxde-wlcom" "$parent/usr/bin/labwc" "$peer" "$pointer" \
                  /usr/bin/bwrap /usr/bin/python3 /usr/bin/dbus-daemon /usr/bin/dbus-monitor; do
    if [ ! -f "$executable" ] || [ ! -x "$executable" ]; then
        printf 'missing executable: %s\n' "$executable" >&2
        exit 66
    fi
done
for script in sandbox.py scenarios.py audit.py; do
    if [ ! -f "$here/$script" ]; then
        printf 'missing harness input: %s\n' "$here/$script" >&2
        exit 66
    fi
done

# These are the retained signed distro compositors and approved native fixtures.
gx_sum=4831f4d763e742227c7b5acdabba3ab5e709459b6b409178e7292199dc373466
parent_sum=0314bd2f3e2d1ccfdba772fce6f8433c42a1178789bdca1df2ab18f8c236f32d
peer_sum=abee7136b361f4d1a92baa413456c064dbf05ecc0a5145c6b0bdf032dab3c5a0
pointer_sum=9670166e24b966e23c98f4da07befb4551ac30724b71fe53e256568f69af7263
printf '%s  %s\n' "$gx_sum" "$gx/usr/bin/gxde-wlcom" "$parent_sum" "$parent/usr/bin/labwc" \
    "$peer_sum" "$peer" "$pointer_sum" "$pointer" > "$out/approved-inputs.sha256"
# Hash once outside, then validate the same bytes again across the private bind mounts.
record_input() {
    sum=$(sha256sum -- "$1")
    sum=${sum%% *}
    printf '%s  %s\n' "$sum" "$1" >> "$out/inputs.sha256"
    if [ "$#" -eq 3 ] && [ "$sum" != "$3" ]; then
        printf 'unapproved input: %s (expected %s, observed %s)\n' "$1" "$3" "$sum" >&2
        exit 65
    fi
    printf '%s  %s\n' "$sum" "$2" >> "$out/sandbox-inputs.sha256"
}
record_input "$consumer" "$guest"
if [ "$entry" = /probe/desktop.py ]; then
    record_input "$here/desktop.py" "$entry"
    record_input "$rejector" /probe/rejector
    record_input "$parent/usr/bin/grim" /lab/usr/bin/grim
fi
case "$mode" in desktop-feedback-*)
    observers="$here/../../../gxde-aios-desktop/tests/fullscreen_authority"
    record_input "$here/feedback_ui.py" /probe/feedback_ui.py
    for script in scene.py contrast_scene.py; do record_input "$observers/$script" "/probe/$script"; done
    for binary in wayland-info wlrctl wtype; do record_input "$parent/usr/bin/$binary" "/lab/usr/bin/$binary"; done
    ;;
esac
record_input "$gx/usr/bin/gxde-wlcom" /gx/usr/bin/gxde-wlcom "$gx_sum"
record_input "$parent/usr/bin/labwc" /lab/usr/bin/labwc "$parent_sum"
record_input "$peer" /probe/peer "$peer_sum"
record_input "$pointer" /probe/pointer "$pointer_sum"
record_input "$here/private-session.sh" /probe/private-session.sh
record_input "$here/sandbox.py" /probe/sandbox.py
record_input "$here/scenarios.py" /probe/scenarios.py
record_input "$here/audit.py" /probe/audit.py
record_input /usr/bin/python3 /usr/bin/python3
record_input /usr/bin/dbus-daemon /usr/bin/dbus-daemon
record_input /usr/bin/dbus-monitor /usr/bin/dbus-monitor
sha256sum -- /usr/bin/bwrap >> "$out/inputs.sha256"

# Keep only runtime assets; no host D-Bus configuration or activation directory is exposed.
set --
if [ "$entry" = /probe/desktop.py ]; then
    set -- --ro-bind "$install" /install --ro-bind "$sdk" /sdk --ro-bind "$rejector" /probe/rejector \
        --ro-bind "$here/desktop.py" "$entry"
else
    set -- --ro-bind "$consumer" "$guest"
fi
case "$mode" in desktop-feedback-*)
    set -- "$@" --ro-bind "$here/feedback_ui.py" /probe/feedback_ui.py
    for script in scene.py contrast_scene.py; do set -- "$@" --ro-bind "$observers/$script" "/probe/$script"; done
    ;;
esac
for dir in X11 xkeyboard-config-2 fonts fontconfig icons locale glib-2.0 mime glvnd vulkan drirc.d wayland qt6; do
    path=/usr/share/$dir
    if [ -d "$path" ]; then set -- "$@" --ro-bind "$path" "$path"; fi
done
if [ -d /usr/local ]; then set -- "$@" --tmpfs /usr/local; fi
for mount in /gx /lab; do
    if [ "$mount" = /gx ]; then root=$gx; else root=$parent; fi
    for dir in usr/share/dbus-1 etc/dbus-1; do
        if [ -d "$root/$dir" ]; then set -- "$@" --tmpfs "$mount/$dir"; fi
    done
done
/usr/bin/bwrap --die-with-parent --new-session --unshare-pid --unshare-ipc --unshare-net --unshare-uts --clearenv \
    --ro-bind /usr /usr --symlink usr/bin /bin --symlink usr/lib /lib --symlink usr/lib64 /lib64 \
    --ro-bind "$gx" /gx --ro-bind "$parent" /lab --tmpfs /usr/share "$@" \
    --proc /proc --dev /dev --tmpfs /run --tmpfs /tmp --dir /etc \
    --ro-bind /etc/passwd /etc/passwd --ro-bind /etc/group /etc/group \
    --ro-bind /etc/fonts /etc/fonts --ro-bind /etc/alternatives /etc/alternatives \
    --ro-bind "$gx/etc/gxde-wlcom" /etc/gxde-wlcom \
    --ro-bind "$gx/usr/share/gxde-wlcom" /usr/share/gxde-wlcom \
    --ro-bind "$peer" /probe/peer --ro-bind "$pointer" /probe/pointer \
    --ro-bind "$here/private-session.sh" /probe/private-session.sh --ro-bind "$here/sandbox.py" /probe/sandbox.py \
    --ro-bind "$here/scenarios.py" /probe/scenarios.py --ro-bind "$here/audit.py" /probe/audit.py \
    --ro-bind "$out/sandbox-inputs.sha256" /probe/inputs.sha256 --bind "$out" /evidence \
    --chdir /evidence --cap-drop ALL \
    --setenv PATH /usr/bin:/bin --setenv HOME /tmp/f030-home --setenv XDG_RUNTIME_DIR /run/f030 \
    --setenv WAYLAND_DISPLAY wayland-0 --setenv XDG_CURRENT_DESKTOP W5-F030 --setenv XDG_SESSION_TYPE wayland \
    --setenv LC_ALL C.UTF-8 --setenv PYTHONDONTWRITEBYTECODE 1 --setenv PYTHONUNBUFFERED 1 \
    --setenv DSH_HOME /tmp/f030-home/dsh --setenv XDG_CONFIG_HOME /tmp/f030-home/.config \
    --setenv XDG_DATA_HOME /tmp/f030-home/.local/share --setenv XDG_DATA_DIRS /usr/share \
    --setenv XDG_CACHE_HOME /tmp/f030-home/.cache --setenv XDG_STATE_HOME /tmp/f030-home/.local/state \
    --setenv DBUS_SYSTEM_BUS_ADDRESS unix:path=/run/f030/no-system-bus \
    --setenv LD_LIBRARY_PATH "/gx/usr/lib/$arch:/lab/usr/lib/$arch" --setenv QT_QPA_PLATFORM wayland \
    --setenv QT_QUICK_BACKEND software --setenv QSG_RENDER_LOOP basic --setenv QT_QUICK_CONTROLS_STYLE Fusion \
    --setenv LIBGL_ALWAYS_SOFTWARE 1 --setenv GSETTINGS_BACKEND memory --setenv OPENBLAS_NUM_THREADS 1 \
    --setenv F030_OUTER_PID "$(readlink /proc/self/ns/pid)" --setenv F030_OUTER_NET "$(readlink /proc/self/ns/net)" \
    --setenv F030_OUTER_MNT "$(readlink /proc/self/ns/mnt)" --setenv F030_OUTER_IPC "$(readlink /proc/self/ns/ipc)" \
    --setenv F030_OUTER_UTS "$(readlink /proc/self/ns/uts)" --setenv F030_CASE batch \
    /usr/bin/python3 -B "$entry" "$mode" < /dev/null > "$out/sandbox.stdout" 2> "$out/sandbox.stderr" 4>&- &
child=$!
set +e
wait "$child"
code=$?
child=
exit "$code"

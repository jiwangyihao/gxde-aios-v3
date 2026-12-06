#!/bin/sh
set -eu
umask 077
ulimit -c 0

if [ "$#" -ne 5 ]; then
    echo 'usage: sh private-session.sh CLIENT_DIR GX_ROOT LAB_ROOT EVIDENCE_BASE equal|mixed|cancel-mixed|grid-first|grid-first-mixed' >&2
    exit 64
fi
mode=$5
case "$mode" in equal|mixed|cancel-mixed) grid_first=0 ;; grid-first|grid-first-mixed) grid_first=1 ;; *) echo 'invalid F132 case' >&2; exit 64 ;; esac
mkdir -p -- "$4"
base=$(realpath -e -- "$4")
out=$(mktemp -d "$base/F132-gxde-$mode.XXXXXX")
printf 'F132 native evidence: %s\n' "$out"
exec 4>&2
exec >>"$out/wrapper.log" 2>&1
child=
stage=inputs
finish() {
    code=$?
    trap - EXIT HUP INT TERM
    printf '%s\n' "$code" > "$out/wrapper.rc"
    printf '{"mode":"%s","stage":"%s","exitCode":%s}\n' "$mode" "$stage" "$code" > "$out/wrapper.json"
    printf 'wrapper stage=%s exitCode=%s\n' "$stage" "$code"
    if [ "$code" -ne 0 ]; then
        printf 'F132 native %s failed at %s (%s): %s\n' "$mode" "$stage" "$code" "$out" >&4
    fi
    exit "$code"
}
interrupt() {
    code=$1
    trap '' HUP INT TERM
    printf '%s\n' "$((code - 128))" > "$out/cancel.signal.tmp"
    mv -- "$out/cancel.signal.tmp" "$out/cancel.signal"
    if [ -n "$child" ]; then
        # Let the private supervisor close the wire log and retain original exits.
        # Only a pidfd for this wrapper's own bwrap child may be signalled here.
        /usr/bin/python3 -I -S -B - "$child" "$$" "$out" <<'PY'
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
    if select.select([descriptor], [], [], 0)[0]:
        sys.exit(0)
    try:
        parent = int(Path(f'/proc/{pid}/stat').read_text().rsplit(')', 1)[1].split()[1])
    except FileNotFoundError:
        sys.exit(0)
    if parent != int(sys.argv[2]):
        sys.exit('refusing to signal a non-child process')
    for seconds, number in ((45, signal.SIGTERM), (2, signal.SIGKILL)):
        if select.select([descriptor], [], [], seconds)[0]:
            break
        try:
            signal.pidfd_send_signal(descriptor, number)
        except ProcessLookupError:
            break
        with (Path(sys.argv[3]) / 'cancel-fallback.log').open('a') as stream:
            stream.write(f'bwrap pid={pid} signal={int(number)}\n')
finally:
    os.close(descriptor)
PY
        set +e
        wait "$child"
        actual=$?
        printf '%s\n' "$actual" > "$out/bwrap.rc"
        child=
    fi
    stage=interrupted
    exit "$code"
}
trap finish EXIT
trap 'interrupt 129' HUP
trap 'interrupt 130' INT
trap 'interrupt 143' TERM
printf 'argument=%s\n' "$@" > "$out/arguments.log"
printf '{"mode":"%s","stage":"launcher","passed":false,"nativeAvailable":false,"scenarioExitCode":null,"auditExitCode":null}\n' "$mode" > "$out/session.json"
printf 'not-started\n' > "$out/scenario.rc"
printf 'not-started\n' > "$out/audit.rc"
printf 'not-started\n' > "$out/sandbox.rc"
printf 'not-started\n' > "$out/bwrap.rc"

clients=$(realpath -e -- "$1")
gx=$(realpath -e -- "$2")
lab=$(realpath -e -- "$3")
here=$(dirname "$(realpath -e -- "$0")")
arch=$(dpkg-architecture -qDEB_HOST_MULTIARCH)
for executable in "$clients/f132_cross_source" "$clients/f132_cross_target" \
                  "$clients/f132_cross_pointer" "$clients/f132_cross_consumer" \
                  "$gx/usr/bin/gxde-wlcom" "$lab/usr/bin/labwc" "$lab/usr/bin/wlr-randr" \
                  /usr/bin/bwrap /usr/bin/python3 /usr/bin/dbus-daemon /usr/bin/dbus-monitor; do
    if [ ! -f "$executable" ] || [ ! -x "$executable" ]; then
        printf 'missing executable: %s\n' "$executable" >&2
        exit 69
    fi
done
scripts='sandbox.py scenario.py audit.py'
if [ "$grid_first" = 1 ]; then scripts="$scripts grid_first.py grid_first_audit.py"; fi
if [ "$mode" != cancel-mixed ] && { [ ! -f "$lab/usr/bin/grim" ] || [ ! -x "$lab/usr/bin/grim" ]; }; then
    echo 'missing native screencopy client' >&2
    exit 69
fi
for script in $scripts; do
    if [ ! -f "$here/$script" ] || [ ! -r "$here/$script" ]; then
        printf 'missing fixture script: %s\n' "$here/$script" >&2
        exit 69
    fi
done
# No host account database, machine identity, D-Bus configuration or home is mounted.
printf 'f132:x:1000:1000:F132 private fixture:/tmp/f132-home:/usr/sbin/nologin\n' > "$out/private.passwd"
printf 'f132:x:1000:\n' > "$out/private.group"

stage=input-hashes
# Retained signed F030 GXDE and F031 labwc, not rebuilt or substituted services.
gx_sum=4831f4d763e742227c7b5acdabba3ab5e709459b6b409178e7292199dc373466
lab_sum=0314bd2f3e2d1ccfdba772fce6f8433c42a1178789bdca1df2ab18f8c236f32d
printf '%s  %s\n' "$gx_sum" "$gx/usr/bin/gxde-wlcom" "$lab_sum" "$lab/usr/bin/labwc" > "$out/approved-inputs.sha256"
record_input() {
    digest=$(sha256sum -- "$1")
    digest=${digest%% *}
    printf '%s  %s\n' "$digest" "$1" >> "$out/inputs.sha256"
    if [ "$#" -eq 3 ] && [ "$digest" != "$3" ]; then
        printf 'unapproved input: %s expected=%s observed=%s\n' "$1" "$3" "$digest" >&2
        exit 65
    fi
    printf '%s  %s\n' "$digest" "$2" >> "$out/sandbox-inputs.sha256"
}
for name in source target pointer consumer; do
    record_input "$clients/f132_cross_$name" "/probe/$name"
done
record_input "$gx/usr/bin/gxde-wlcom" /gx/usr/bin/gxde-wlcom "$gx_sum"
record_input "$lab/usr/bin/labwc" /lab/usr/bin/labwc "$lab_sum"
record_input "$lab/usr/bin/wlr-randr" /lab/usr/bin/wlr-randr
if [ "$mode" != cancel-mixed ]; then record_input "$lab/usr/bin/grim" /lab/usr/bin/grim; fi
for script in private-session.sh $scripts; do
    record_input "$here/$script" "/probe/$script"
done
for executable in bwrap python3 dbus-daemon dbus-monitor; do
    record_input "/usr/bin/$executable" "/usr/bin/$executable"
done
record_input "$out/private.passwd" /etc/passwd
record_input "$out/private.group" /etc/group

# Expose only runtime assets from /usr/share; in particular no D-Bus activation
# directories from the host or either retained runtime are visible.
set --
for dir in X11 xkeyboard-config-2 fonts fontconfig icons locale glib-2.0 mime glvnd vulkan drirc.d wayland qt6; do
    path=/usr/share/$dir
    if [ -d "$path" ]; then set -- "$@" --ro-bind "$path" "$path"; fi
done
if [ -d /usr/local ]; then set -- "$@" --tmpfs /usr/local; fi
for mount in /gx /lab; do
    if [ "$mount" = /gx ]; then root=$gx; else root=$lab; fi
    for dir in usr/share/dbus-1 etc/dbus-1; do
        if [ -d "$root/$dir" ]; then set -- "$@" --tmpfs "$mount/$dir"; fi
    done
done
if [ "$grid_first" = 1 ]; then
    set -- "$@" --ro-bind "$here/grid_first.py" /probe/grid_first.py \
        --ro-bind "$here/grid_first_audit.py" /probe/grid_first_audit.py
fi
stage=bwrap
/usr/bin/bwrap --die-with-parent --new-session --unshare-user --uid 1000 --gid 1000 \
    --unshare-pid --unshare-ipc --unshare-net --unshare-uts --clearenv \
    --ro-bind /usr /usr --symlink usr/bin /bin --symlink usr/lib /lib --symlink usr/lib64 /lib64 \
    --ro-bind "$gx" /gx --ro-bind "$lab" /lab --tmpfs /usr/share "$@" \
    --proc /proc --dev /dev --tmpfs /run --tmpfs /tmp --dir /etc \
    --ro-bind "$out/private.passwd" /etc/passwd --ro-bind "$out/private.group" /etc/group \
    --ro-bind /etc/fonts /etc/fonts --ro-bind /etc/alternatives /etc/alternatives \
    --ro-bind "$gx/etc/gxde-wlcom" /etc/gxde-wlcom \
    --ro-bind "$gx/usr/share/gxde-wlcom" /usr/share/gxde-wlcom \
    --ro-bind "$clients/f132_cross_source" /probe/source --ro-bind "$clients/f132_cross_target" /probe/target \
    --ro-bind "$clients/f132_cross_pointer" /probe/pointer --ro-bind "$clients/f132_cross_consumer" /probe/consumer \
    --ro-bind "$here/private-session.sh" /probe/private-session.sh --ro-bind "$here/sandbox.py" /probe/sandbox.py \
    --ro-bind "$here/scenario.py" /probe/scenario.py --ro-bind "$here/audit.py" /probe/audit.py \
    --ro-bind "$out/sandbox-inputs.sha256" /probe/inputs.sha256 --bind "$out" /evidence \
    --chdir /tmp --cap-drop ALL \
    --setenv PATH /usr/bin:/bin --setenv HOME /tmp/f132-home --setenv USER f132 --setenv LOGNAME f132 \
    --setenv XDG_RUNTIME_DIR /run/f132 --setenv WAYLAND_DISPLAY wayland-0 --setenv WAYLAND_DEBUG 1 \
    --setenv DBUS_SESSION_BUS_ADDRESS unix:path=/run/f132/bus \
    --setenv DBUS_SYSTEM_BUS_ADDRESS unix:path=/run/f132/no-system-bus \
    --setenv XDG_CURRENT_DESKTOP W5-F132 --setenv XDG_SESSION_TYPE wayland --setenv QT_QPA_PLATFORM wayland \
    --setenv DSH_HOME /tmp/f132-home/dsh --setenv XDG_CONFIG_HOME /tmp/f132-home/.config \
    --setenv XDG_CONFIG_DIRS /tmp/f132-home/empty --setenv XDG_DATA_HOME /tmp/f132-home/.local/share \
    --setenv XDG_DATA_DIRS /usr/share --setenv XDG_CACHE_HOME /tmp/f132-home/.cache \
    --setenv XDG_STATE_HOME /tmp/f132-home/.local/state \
    --setenv LC_ALL C.UTF-8 --setenv PYTHONDONTWRITEBYTECODE 1 --setenv PYTHONUNBUFFERED 1 \
    --setenv LD_LIBRARY_PATH "/gx/usr/lib/$arch:/lab/usr/lib/$arch" \
    --setenv QT_QUICK_BACKEND software --setenv QSG_RENDER_LOOP basic --setenv QT_QUICK_CONTROLS_STYLE Fusion \
    --setenv LIBGL_ALWAYS_SOFTWARE 1 --setenv GSETTINGS_BACKEND memory --setenv OPENBLAS_NUM_THREADS 1 \
    --setenv F132_OUTER_PID "$(readlink /proc/self/ns/pid)" --setenv F132_OUTER_NET "$(readlink /proc/self/ns/net)" \
    --setenv F132_OUTER_MNT "$(readlink /proc/self/ns/mnt)" --setenv F132_OUTER_IPC "$(readlink /proc/self/ns/ipc)" \
    --setenv F132_OUTER_UTS "$(readlink /proc/self/ns/uts)" --setenv F132_OUTER_USER "$(readlink /proc/self/ns/user)" \
    /usr/bin/python3 -B /probe/sandbox.py "$mode" < /dev/null > "$out/sandbox.stdout" 2> "$out/sandbox.stderr" 4>&- &
child=$!
set +e
wait "$child"
code=$?
child=
printf '%s\n' "$code" > "$out/bwrap.rc"
if [ "$code" -eq 0 ]; then stage=finished; fi
exit "$code"

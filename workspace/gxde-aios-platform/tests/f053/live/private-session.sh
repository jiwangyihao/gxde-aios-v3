#!/bin/sh
# Test-only: native Wayland server and clients share only this private session.
set -eu
umask 077
ulimit -c 0
if [ "${1-}" = --inside ]; then
    [ "$#" -eq 1 ] && [ "$HOME" = /tmp/f053-home ] && [ "$XDG_RUNTIME_DIR" = /run/f053 ]
    [ -z "${DISPLAY-}${WAYLAND_DISPLAY-}${WAYLAND_SOCKET-}${DBUS_SESSION_BUS_ADDRESS-}${QT_SCALE_FACTOR-}${QT_SCREEN_SCALE_FACTORS-}" ]
    for ns in mnt net pid ipc; do
        outer=$(printenv "F053_OUTER_$(printf %s "$ns" | tr '[:lower:]' '[:upper:]')")
        [ "$outer" != "$(readlink /proc/self/ns/$ns)" ]
    done
    for path in /dev/input /dev/dri /run/user /tmp/.X11-unix; do [ ! -e "$path" ]; done
    mkdir -p -m 700 "$HOME" "$XDG_RUNTIME_DIR" "$XDG_CONFIG_HOME" "$XDG_DATA_HOME" "$XDG_CACHE_HOME" "$XDG_STATE_HOME" "$DSH_HOME" "$DSH_AGENTS_HOME" "$XDG_RUNTIME_DIR/empty-services"
    cat >"$XDG_RUNTIME_DIR/bus.conf" <<'BUS'
<busconfig><type>session</type><listen>unix:path=/run/f053/bus</listen><auth>EXTERNAL</auth>
<servicedir>/run/f053/empty-services</servicedir><policy context="default"><allow user="*"/><allow own="*"/>
<allow send_destination="*"/><allow receive_sender="*"/></policy></busconfig>
BUS
    sha256sum --check --strict /probe/inputs.sha256 > /evidence/verified-inputs.log
    status=0; audit=0
    timeout --kill-after=3s 88s dbus-run-session --config-file="$XDG_RUNTIME_DIR/bus.conf" -- \
        /usr/bin/python3 -B /probe/journey.py > /evidence/journey.stdout 2> /evidence/journey.stderr || status=$?
    printf '%s\n' "$status" > /evidence/journey.exit
    timeout --kill-after=2s 15s /usr/bin/python3 -B /probe/audit.py /evidence \
        > /evidence/audit.stdout 2> /evidence/audit.stderr || audit=$?
    printf '%s\n' "$audit" > /evidence/audit.exit
    [ "$status" -eq 0 ] || exit "$status"
    exit "$audit"
fi
[ "$#" -eq 5 ] || { echo 'usage: private-session.sh DESKTOP OBSERVER SERVER_TRACE LABWC_RUNTIME OUTSIDE_SOURCE_EVIDENCE' >&2; exit 64; }
here=$(dirname "$(realpath -e "$0")"); workspace=$(realpath -e "$here/../../../..")
app=$(realpath -e "$1"); observer=$(realpath -e "$2"); logger=$(realpath -e "$3")
lab=$(realpath -e "$4"); base=$(realpath -m "$5")
case "$base/" in "$workspace/"*) echo 'Use a private evidence directory outside the sources' >&2; exit 64 ;; esac
mkdir -p "$base"; out=$(mktemp -d "$base/live-dpi.XXXXXXXX")
printf 'F053 live Wayland evidence: %s\n' "$out"
record() {
    h=$(sha256sum -- "$1"); h=${h%% *}
    printf '%s  %s\n' "$h" "$1" >> "$out/host-inputs.sha256"
    printf '%s  %s\n' "$h" "$2" >> "$out/inputs.sha256"
}
record "$app" /probe/gxde-aios-desktop; record "$observer" /probe/placement.so
record "$logger" /probe/server-trace.so
for f in private-session.sh journey.py audit.py; do record "$here/$f" "/probe/$f"; done
for t in labwc wlr-randr wlrctl wtype wayland-info Xwayland; do record "$lab/usr/bin/$t" "/lab/usr/bin/$t"; done
printf 'portal:x:1000:1000:Private Portal:/tmp/f053-home:/bin/false\n' > "$out/private.passwd"
printf 'portal:x:1000:\n' > "$out/private.group"
tr -d '-' < /proc/sys/kernel/random/uuid > "$out/machine-id"
arch=$(dpkg-architecture -qDEB_HOST_MULTIARCH)
set --
for dir in /usr/local /usr/share/dbus-1/services; do
    if [ -d "$dir" ]; then set -- "$@" --tmpfs "$dir"; fi
done
for dir in usr/share/dbus-1/services etc/xdg/autostart; do
    if [ -d "$lab/$dir" ]; then set -- "$@" --tmpfs "/lab/$dir"; fi
done
status=0
bwrap --die-with-parent --new-session --unshare-all --uid 1000 --gid 1000 --cap-drop ALL --clearenv \
    --ro-bind /usr /usr --symlink usr/bin /bin --symlink usr/lib /lib --symlink usr/lib64 /lib64 \
    --ro-bind "$lab" /lab "$@" --proc /proc --dev /dev --tmpfs /dev/shm --tmpfs /run --tmpfs /tmp --dir /etc \
    --ro-bind /etc/fonts /etc/fonts --ro-bind /etc/alternatives /etc/alternatives \
    --ro-bind "$out/private.passwd" /etc/passwd --ro-bind "$out/private.group" /etc/group --ro-bind "$out/machine-id" /etc/machine-id \
    --ro-bind "$app" /probe/gxde-aios-desktop --ro-bind "$observer" /probe/placement.so \
    --ro-bind "$logger" /probe/server-trace.so \
    --ro-bind "$here/journey.py" /probe/journey.py --ro-bind "$here/audit.py" /probe/audit.py --ro-bind "$here/private-session.sh" /probe/private-session.sh \
    --ro-bind "$out/inputs.sha256" /probe/inputs.sha256 --bind "$out" /evidence --chdir /tmp \
    --setenv PATH /lab/usr/bin:/usr/bin:/bin --setenv LD_LIBRARY_PATH "/lab/usr/lib/$arch" \
    --setenv HOME /tmp/f053-home --setenv USER portal --setenv LOGNAME portal --setenv XDG_RUNTIME_DIR /run/f053 \
    --setenv XDG_CONFIG_HOME /tmp/f053-home/config --setenv XDG_DATA_HOME /tmp/f053-home/data \
    --setenv XDG_STATE_HOME /tmp/f053-home/state --setenv XDG_CACHE_HOME /tmp/f053-home/cache \
    --setenv DSH_HOME /tmp/f053-home/dsh --setenv DSH_AGENTS_HOME /tmp/f053-home/agents \
    --setenv DBUS_SYSTEM_BUS_ADDRESS unix:path=/run/f053/no-system-bus --setenv XDG_CURRENT_DESKTOP W5-F053 \
    --setenv XDG_SESSION_TYPE wayland --setenv QT_QPA_PLATFORM wayland --setenv QT_QUICK_BACKEND software \
    --setenv QSG_RENDER_LOOP basic --setenv LIBGL_ALWAYS_SOFTWARE 1 --setenv GSETTINGS_BACKEND memory \
    --setenv DSH_TELEMETRY_DISABLED 1 --setenv OTEL_SDK_DISABLED true --setenv LABWC_UPDATE_ACTIVATION_ENV 0 \
    --setenv PYTHONDONTWRITEBYTECODE 1 --setenv LC_ALL C.UTF-8 --setenv F053_OUTER_MNT "$(readlink /proc/self/ns/mnt)" \
    --setenv F053_OUTER_NET "$(readlink /proc/self/ns/net)" --setenv F053_OUTER_PID "$(readlink /proc/self/ns/pid)" \
    --setenv F053_OUTER_IPC "$(readlink /proc/self/ns/ipc)" -- /bin/sh /probe/private-session.sh --inside \
    > "$out/launcher.stdout" 2> "$out/launcher.stderr" || status=$?
printf '%s\n' "$status" > "$out/launcher.exit"
if [ "$status" -ne 0 ]; then printf 'F053 exited %s; see %s\n' "$status" "$out" >&2; fi
exit "$status"

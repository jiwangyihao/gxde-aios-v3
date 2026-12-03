#!/bin/sh
set -eu
umask 077
ulimit -c 0
if [ "$#" -ne 4 ]; then
    echo 'usage: sh private-session.sh <f132_absent_client> <F132_LAB_ROOT> <outside-source-evidence> equal|mixed' >&2
    exit 64
fi
case "$4" in equal|mixed) mode=$4 ;; *) exit 64 ;; esac
here=$(dirname "$(realpath -e -- "$0")")
source_root=$(realpath -e -- "$here/../../..")
base=$(realpath -m -- "$3")
case "$base/" in "$source_root/"*) echo 'Evidence must be outside the source tree' >&2; exit 64 ;; esac
mkdir -p -- "$base"
out=$(mktemp -d "$base/F132-absent-dual-$mode.XXXXXX")
printf 'F132 absent dual evidence: %s\n' "$out"
exec 4>&2
exec >"$out/wrapper.stdout" 2>"$out/wrapper.stderr"
child=
finish() {
    code=$?
    trap - EXIT HUP INT TERM
    if [ -n "$child" ]; then kill -TERM "$child" 2>/dev/null || :; wait "$child" 2>/dev/null || :; fi
    printf '%s\n' "$code" > "$out/wrapper.exit"
    if [ ! -s "$out/result.json" ]; then
        printf '{"case":"F132-absent-dual","passed":false,"stage":"wrapper","exitCode":%s}\n' "$code" > "$out/result.json"
    fi
    if [ "$code" -ne 0 ]; then cat "$out/wrapper.stderr" >&4; fi
    exit "$code"
}
trap finish EXIT
trap 'exit 129' HUP
trap 'exit 130' INT
trap 'exit 143' TERM
app=$(realpath -e -- "$1")
lab=$(realpath -e -- "$2")
arch=$(dpkg-architecture -qDEB_HOST_MULTIARCH)
for binary in "$app" "$lab/usr/bin/labwc" "$lab/usr/bin/wlr-randr" "$lab/usr/bin/wayland-info" \
              /usr/bin/bwrap /usr/bin/python3 /usr/bin/dbus-daemon /usr/bin/dbus-monitor; do
    test -x "$binary" || { echo "Missing executable: $binary" >&2; exit 69; }
done
record_input() {
    sum=$(sha256sum "$1"); sum=${sum%% *}
    if [ "$#" -eq 3 ] && [ "$sum" != "$3" ]; then echo "Unapproved runtime: $1" >&2; exit 65; fi
    printf '%s  %s\n' "$sum" "$1" >> "$out/host-inputs.sha256"
    printf '%s  %s\n' "$sum" "$2" >> "$out/sandbox-inputs.sha256"
}
record_input "$app" /probe/client
record_input "$lab/usr/bin/labwc" /lab/usr/bin/labwc 0314bd2f3e2d1ccfdba772fce6f8433c42a1178789bdca1df2ab18f8c236f32d
record_input "$lab/usr/bin/wlr-randr" /lab/usr/bin/wlr-randr 36426769858842acca393f06b008055b3e0ed8f38efb1890feece76344d01844
record_input "$lab/usr/bin/wayland-info" /lab/usr/bin/wayland-info fc4e9cbc44da6fce2e8d7fdf4aeee1f306b22af9dba0a191299eef46facb9939
record_input "$lab/usr/bin/Xwayland" /lab/usr/bin/Xwayland
for file in private-session.sh driver.py client.cpp CMakeLists.txt; do record_input "$here/$file" "/probe/$file"; done
record_input "$here/../gxde/native_private.h" /probe/native_private.h
for name in bwrap python3 dbus-daemon dbus-monitor; do record_input "/usr/bin/$name" "/usr/bin/$name"; done
printf 'f132:x:1000:1000:F132 private fixture:/tmp/f132-home:/usr/sbin/nologin\n' > "$out/private.passwd"
printf 'f132:x:1000:\n' > "$out/private.group"
record_input "$out/private.passwd" /etc/passwd
record_input "$out/private.group" /etc/group
# No host account database, home, network, devices, sockets or D-Bus service assets.
set --
for dir in X11 xkeyboard-config-2 fonts fontconfig icons locale glib-2.0 mime glvnd drirc.d wayland qt6; do
    if [ -d "/usr/share/$dir" ]; then set -- "$@" --ro-bind "/usr/share/$dir" "/usr/share/$dir"; fi
done
if [ -d /usr/local ]; then set -- "$@" --tmpfs /usr/local; fi
for dir in usr/share/dbus-1 usr/share/applications etc/dbus-1 etc/xdg/autostart; do
    if [ -d "$lab/$dir" ]; then set -- "$@" --tmpfs "/lab/$dir"; fi
done
/usr/bin/bwrap --die-with-parent --new-session --unshare-user --uid 1000 --gid 1000 \
    --unshare-pid --unshare-ipc --unshare-net --unshare-uts --clearenv \
    --ro-bind /usr /usr --symlink usr/bin /bin --symlink usr/lib /lib --symlink usr/lib64 /lib64 \
    --ro-bind "$lab" /lab --tmpfs /usr/share "$@" \
    --proc /proc --dev /dev --tmpfs /run --tmpfs /tmp --dir /etc \
    --ro-bind "$out/private.passwd" /etc/passwd --ro-bind "$out/private.group" /etc/group \
    --ro-bind /etc/fonts /etc/fonts --ro-bind /etc/alternatives /etc/alternatives \
    --ro-bind "$app" /probe/client --ro-bind "$here/driver.py" /probe/driver.py \
    --ro-bind "$here/private-session.sh" /probe/private-session.sh --ro-bind "$here/client.cpp" /probe/client.cpp \
    --ro-bind "$here/CMakeLists.txt" /probe/CMakeLists.txt --ro-bind "$here/../gxde/native_private.h" /probe/native_private.h \
    --ro-bind "$out/sandbox-inputs.sha256" /probe/inputs.sha256 --bind "$out" /evidence \
    --chdir /tmp --cap-drop ALL \
    --setenv PATH /usr/bin:/bin --setenv HOME /tmp/f132-home --setenv USER f132 --setenv LOGNAME f132 \
    --setenv XDG_RUNTIME_DIR /run/f132 --setenv XDG_CONFIG_HOME /tmp/f132-home/config \
    --setenv XDG_CONFIG_DIRS /run/f132/empty --setenv XDG_DATA_HOME /tmp/f132-home/data \
    --setenv XDG_DATA_DIRS /usr/share --setenv XDG_CACHE_HOME /tmp/f132-home/cache \
    --setenv XDG_CURRENT_DESKTOP W5-F132-ABSENT-DUAL --setenv XDG_SESSION_TYPE wayland \
    --setenv QT_QPA_PLATFORM wayland --setenv QT_WAYLAND_DISABLE_WINDOWDECORATION 1 \
    --setenv LD_LIBRARY_PATH "/lab/usr/lib/$arch" --setenv LIBGL_ALWAYS_SOFTWARE 1 \
    --setenv WLR_BACKENDS headless --setenv WLR_RENDERER pixman --setenv WLR_HEADLESS_OUTPUTS 2 \
    --setenv WLR_XWAYLAND /lab/usr/bin/Xwayland \
    --setenv LABWC_UPDATE_ACTIVATION_ENV 0 --setenv GSETTINGS_BACKEND memory \
    --setenv LC_ALL C.UTF-8 --setenv PYTHONDONTWRITEBYTECODE 1 --setenv PYTHONUNBUFFERED 1 \
    --setenv F132_OUTER_PID "$(readlink /proc/self/ns/pid)" --setenv F132_OUTER_NET "$(readlink /proc/self/ns/net)" \
    --setenv F132_OUTER_MNT "$(readlink /proc/self/ns/mnt)" --setenv F132_OUTER_IPC "$(readlink /proc/self/ns/ipc)" \
    --setenv F132_OUTER_UTS "$(readlink /proc/self/ns/uts)" --setenv F132_OUTER_USER "$(readlink /proc/self/ns/user)" \
    /usr/bin/python3 -B /probe/driver.py "$mode" < /dev/null > "$out/driver.stdout" 2> "$out/driver.stderr" 4>&- &
child=$!
set +e
wait "$child"
code=$?
child=
printf '%s\n' "$code" > "$out/bwrap.exit"
exit "$code"

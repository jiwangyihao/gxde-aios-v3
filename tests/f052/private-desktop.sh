#!/bin/sh
# No inherited desktop sockets, service activation, accounts or network. All children
# (including the window manager and the ordinary fullscreen app) die with this PID namespace.
set -eu
binary=$(realpath "$1"); check=$2
compare=0
case "$check" in
    providerEdges|shellObservation) ;;
    compareLegacy) check=shellObservation; compare=1 ;;
    *) exit 2 ;;
esac
exec bwrap --die-with-parent --new-session --unshare-net --unshare-ipc --unshare-pid --clearenv \
    --ro-bind /usr /usr --symlink usr/bin /bin --symlink usr/lib /lib --symlink usr/lib64 /lib64 \
    --dev /dev --proc /proc --tmpfs /tmp --tmpfs /run --dir /var/lib/xkb --dir /etc \
    --ro-bind /etc/alternatives /etc/alternatives --ro-bind /etc/fonts /etc/fonts \
    --ro-bind /etc/machine-id /etc/machine-id --ro-bind /etc/passwd /etc/passwd --ro-bind /etc/group /etc/group \
    --ro-bind-try /etc/xdg/openbox /etc/xdg/openbox --tmpfs /usr/share/dbus-1/services \
    --ro-bind "$binary" /w5/f052 --chdir /tmp --cap-drop ALL \
    --setenv PATH /usr/bin:/bin --setenv HOME /tmp/w5-home --setenv XDG_RUNTIME_DIR /run/w5 \
    --setenv QT_QPA_PLATFORM xcb --setenv QT_QUICK_BACKEND software --setenv QT_QUICK_CONTROLS_STYLE Fusion \
    --setenv LC_ALL C.UTF-8 --setenv XDG_SESSION_TYPE x11 --setenv XDG_CURRENT_DESKTOP W5-F052 \
    --setenv F052_PARENT_NET "$(readlink /proc/self/ns/net)" --setenv F052_PARENT_PID "$(readlink /proc/self/ns/pid)" \
    --setenv F052_CASE "$check" --setenv F052_COMPARE "$compare" \
    /bin/sh -ec 'umask 077; mkdir -m 700 "$HOME" "$XDG_RUNTIME_DIR"; exec xvfb-run -n 94 -e /dev/stderr -s "-screen 0 1280x900x24 -nolisten tcp" dbus-run-session -- /w5/f052 "$F052_CASE"'

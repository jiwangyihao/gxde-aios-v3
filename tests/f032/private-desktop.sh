#!/bin/sh
# No inherited display, physical input devices, selection service, session bus or network.
set -eu
exe=$(realpath "$1")
exec bwrap --die-with-parent --new-session --unshare-pid --unshare-net --unshare-ipc --clearenv \
    --ro-bind /usr /usr --symlink usr/bin /bin --symlink usr/lib /lib --symlink usr/lib64 /lib64 \
    --dev /dev --proc /proc --tmpfs /tmp --tmpfs /run --dir /var/lib/xkb --dir /etc \
    --ro-bind /etc/passwd /etc/passwd --ro-bind /etc/group /etc/group --ro-bind /etc/machine-id /etc/machine-id \
    --ro-bind /etc/alternatives /etc/alternatives --ro-bind /etc/fonts /etc/fonts --tmpfs /usr/share/dbus-1/services \
    --ro-bind "$exe" /w5/f032 --chdir /tmp --cap-drop ALL \
    --setenv PATH /usr/bin:/bin --setenv HOME /tmp/f032-home --setenv XDG_RUNTIME_DIR /run/f032 \
    --setenv QT_QPA_PLATFORM xcb --setenv XDG_CURRENT_DESKTOP W5-F032 --setenv LC_ALL C.UTF-8 \
    --setenv F032_OUTER_NET "$(readlink /proc/self/ns/net)" --setenv F032_OUTER_PID "$(readlink /proc/self/ns/pid)" \
    /bin/sh -ec 'umask 077; mkdir -m 700 "$HOME" "$XDG_RUNTIME_DIR"; exec xvfb-run -n 96 -e /dev/stderr -s "-screen 0 1024x768x24 -nolisten tcp" dbus-run-session -- /w5/f032'

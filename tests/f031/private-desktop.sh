#!/bin/sh
# New PID/network/IPC/mount namespaces, private X socket and buses. No host GPU or input devices.
set -eu
bin=$(realpath "$1"); shift
exec bwrap --die-with-parent --new-session --unshare-pid --unshare-net --unshare-ipc --clearenv \
    --ro-bind /usr /usr --symlink usr/bin /bin --symlink usr/lib /lib --symlink usr/lib64 /lib64 \
    --proc /proc --dev /dev --tmpfs /tmp --tmpfs /run --dir /var/lib/xkb --dir /etc \
    --ro-bind /etc/alternatives /etc/alternatives --ro-bind /etc/fonts /etc/fonts --ro-bind /etc/machine-id /etc/machine-id \
    --ro-bind /etc/passwd /etc/passwd --ro-bind /etc/group /etc/group --tmpfs /usr/share/dbus-1/services \
    --ro-bind "$bin" /w5/probe --chdir /tmp --cap-drop ALL \
    --setenv PATH /usr/bin:/bin --setenv HOME /tmp/w5-home --setenv XDG_RUNTIME_DIR /run/w5 \
    --setenv QT_QPA_PLATFORM xcb --setenv LC_ALL C.UTF-8 --setenv XDG_CURRENT_DESKTOP W5-F031 \
    --setenv F031_PARENT_NET "$(readlink /proc/self/ns/net)" --setenv F031_PARENT_PID "$(readlink /proc/self/ns/pid)" \
    /bin/sh -ec 'umask 077; mkdir -m 700 "$HOME" "$XDG_RUNTIME_DIR"; exec xvfb-run -n 95 -e /dev/stderr -s "-screen 0 1024x768x24 -nolisten tcp" dbus-run-session -- /w5/probe "$@"' sh "$@"

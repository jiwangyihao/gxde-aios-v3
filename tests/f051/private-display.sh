#!/bin/sh
set -eu
app=$(realpath "$1"); driver=$(realpath "$2"); base=$(dirname "$driver")/evidence
mkdir -p "$base"; out=$(mktemp -d "$base/layout.XXXXXX"); printf 'F051 evidence: %s\n' "$out"
exec bwrap --die-with-parent --new-session --unshare-net --unshare-pid --unshare-ipc --clearenv \
    --ro-bind /usr /usr --symlink usr/bin /bin --symlink usr/lib /lib --symlink usr/lib64 /lib64 \
    --dev /dev --proc /proc --tmpfs /tmp --tmpfs /run --dir /var/lib/xkb \
    --ro-bind /etc/machine-id /etc/machine-id --ro-bind /etc/passwd /etc/passwd --ro-bind /etc/group /etc/group \
    --ro-bind /etc/alternatives /etc/alternatives --ro-bind /etc/fonts /etc/fonts --tmpfs /usr/share/dbus-1/services \
    --ro-bind "$app" /w5/todo --ro-bind "$driver" /w5/layout --bind "$out" /evidence --chdir /tmp --cap-drop ALL \
    --setenv PATH /usr/bin:/bin --setenv HOME /tmp/f051-home --setenv XDG_RUNTIME_DIR /run/f051 \
    --setenv XDG_SESSION_TYPE x11 --setenv XDG_CURRENT_DESKTOP W5-F051 --setenv GSETTINGS_BACKEND memory \
    --setenv QT_QPA_PLATFORM xcb --setenv QT_SCALE_FACTOR 1 --setenv QT_QUICK_BACKEND software --setenv LC_ALL C.UTF-8 \
    --setenv F051_OUTER_NET "$(readlink /proc/self/ns/net)" --setenv F051_OUTER_PID "$(readlink /proc/self/ns/pid)" \
    /bin/sh -ec 'umask 077; mkdir -m 700 "$HOME" "$XDG_RUNTIME_DIR"; auth="$XDG_RUNTIME_DIR/Xauthority"; : > "$auth";
        exec xvfb-run -f "$auth" -n 96 -e /dev/stderr -s "-screen 0 1600x1000x24 -nolisten tcp" dbus-run-session -- /w5/layout'

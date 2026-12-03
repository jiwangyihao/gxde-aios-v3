#!/bin/sh
# The grid owns its private X11 actors. Only the real Portal regression runtime is mounted alongside them.
set -eu
umask 077
bin=$(realpath -e "$1"); runtime=$(realpath -e "$2"); shift 2
test -x "$runtime/node_modules/node/bin/node" && test -f "$runtime/packages/portal/dist/index.js"
exec bwrap --die-with-parent --new-session --unshare-all --clearenv \
    --ro-bind /usr /usr --symlink usr/bin /bin --symlink usr/lib /lib --symlink usr/lib64 /lib64 \
    --proc /proc --dev /dev --tmpfs /tmp --tmpfs /run --dir /var/lib/xkb --dir /etc \
    --ro-bind /etc/alternatives /etc/alternatives --ro-bind /etc/fonts /etc/fonts --ro-bind /etc/machine-id /etc/machine-id \
    --ro-bind /etc/passwd /etc/passwd --ro-bind /etc/group /etc/group --tmpfs /usr/share/dbus-1/services \
    --ro-bind "$bin" /w5/probe --ro-bind "$runtime" /mnt/runtime --chdir /tmp --cap-drop ALL \
    --setenv GXDE_PORTAL_TEST_RUNTIME /mnt/runtime --setenv PATH /mnt/runtime/node_modules/node/bin:/usr/bin:/bin \
    --setenv HOME /tmp/grid-home --setenv XDG_RUNTIME_DIR /run/grid --setenv LC_ALL C.UTF-8 \
    --setenv QT_QPA_PLATFORM xcb --setenv XDG_CURRENT_DESKTOP W5-F031 \
    --setenv F031_PARENT_NET "$(readlink /proc/self/ns/net)" --setenv F031_PARENT_PID "$(readlink /proc/self/ns/pid)" \
    /bin/sh -ec 'umask 077; mkdir -m 700 "$HOME" "$XDG_RUNTIME_DIR"; exec xvfb-run -n 95 -e /dev/stderr -s "-screen 0 1024x768x24 -nolisten tcp" dbus-run-session -- /w5/probe "$@"' sh "$@"

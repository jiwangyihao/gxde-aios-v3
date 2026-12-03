#!/bin/sh
# This run cannot reach the login display, session bus, physical devices or network.
# bwrap owns the new PID namespace (including D-Bus-activated descendants); it
# waits for the command and the kernel reaps that namespace even after a crash.
set -eu
bwrap=$1; root=$(realpath "$2"); testbin=$(realpath "$3")
shift 3
case $# in
    0) set -- /w5/observation ;;
    3) helper=$(realpath "$1"); provider=$(realpath "$2"); node=$(realpath "$3")
       set -- /w5/node --test /w5/provider/test/revocation.mjs ;;
    *) exit 2 ;;
esac
# Save the private command as positional arguments, before prepending bwrap mounts.
set -- /bin/sh -ec 'umask 077; mkdir -m 700 "$HOME" "$XDG_RUNTIME_DIR"; exec xvfb-run -e /dev/stderr -n 93 -s "-screen 0 800x600x24 -nolisten tcp" dbus-run-session -- "$@"' sh "$@"
if [ -n "${helper:-}" ]; then
    set -- --ro-bind "$helper" /w5/helper --ro-bind "$provider" /w5/provider --ro-bind "$node" /w5/node "$@"
    # Debian/Ubuntu Node externalizes built-ins into this distribution-owned directory.
    set -- --ro-bind-try /usr/share/nodejs /usr/share/nodejs "$@"
fi
for component in usr/libexec/at-spi-bus-launcher usr/libexec/at-spi2-registryd \
    usr/share/defaults/at-spi2/accessibility.conf usr/share/dbus-1/services/org.a11y.Bus.service \
    usr/share/dbus-1/accessibility-services/org.a11y.atspi.Registry.service; do
    if ! test -f "$root/$component"; then echo "Missing real AT-SPI component: $root/$component" >&2; exit 1; fi
done
# Mount only the two distribution activation records, at their real absolute
# paths. Do not register services on the host, rewrite policies, or run postinst.
exec "$bwrap" --die-with-parent --new-session --unshare-net --unshare-ipc --unshare-pid --clearenv \
    --ro-bind /usr /usr --symlink usr/bin /bin --symlink usr/lib /lib --symlink usr/lib64 /lib64 \
    --dev /dev --proc /proc --tmpfs /tmp --tmpfs /run --dir /etc \
    --ro-bind /etc/machine-id /etc/machine-id --ro-bind /etc/passwd /etc/passwd --ro-bind /etc/group /etc/group \
    --ro-bind /etc/alternatives /etc/alternatives --ro-bind /etc/fonts /etc/fonts --tmpfs /usr/libexec --tmpfs /usr/share \
    --ro-bind /usr/share/X11 /usr/share/X11 --ro-bind /usr/share/fonts /usr/share/fonts \
    --ro-bind-try /usr/share/xkeyboard-config-2 /usr/share/xkeyboard-config-2 --dir /var/lib/xkb \
    --ro-bind /usr/share/fontconfig /usr/share/fontconfig --ro-bind /usr/share/glib-2.0 /usr/share/glib-2.0 \
    --ro-bind /usr/share/dbus-1/session.conf /usr/share/dbus-1/session.conf \
    --ro-bind "$root/usr/libexec/at-spi-bus-launcher" /usr/libexec/at-spi-bus-launcher \
    --ro-bind "$root/usr/libexec/at-spi2-registryd" /usr/libexec/at-spi2-registryd \
    --ro-bind "$root/usr/share/defaults/at-spi2/accessibility.conf" /usr/share/defaults/at-spi2/accessibility.conf \
    --ro-bind "$root/usr/share/dbus-1/services/org.a11y.Bus.service" /usr/share/dbus-1/services/org.a11y.Bus.service \
    --ro-bind "$root/usr/share/dbus-1/accessibility-services/org.a11y.atspi.Registry.service" /usr/share/dbus-1/accessibility-services/org.a11y.atspi.Registry.service \
    --ro-bind "$testbin" /w5/observation --chdir /tmp --cap-drop ALL \
    --setenv PATH /usr/bin:/bin --setenv HOME /tmp/home --setenv XDG_RUNTIME_DIR /run/w5 \
    --setenv XDG_DATA_DIRS /usr/share --setenv QT_QPA_PLATFORM xcb --setenv XDG_SESSION_TYPE x11 \
    --setenv QT_LINUX_ACCESSIBILITY_ALWAYS_ON 1 --setenv GSETTINGS_BACKEND memory --setenv LC_ALL C.UTF-8 \
    --setenv W5_PARENT_NET "$(readlink /proc/self/ns/net)" --setenv W5_PARENT_PIDNS "$(readlink /proc/self/ns/pid)" \
    "$@"

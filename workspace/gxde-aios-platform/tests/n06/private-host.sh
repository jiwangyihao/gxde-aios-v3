#!/bin/sh
# Real services in a fresh private desktop; no login bus, host home, devices or network.
set -eu
runtime=$(realpath "$1"); w3=$(realpath "$2"); helper=$(realpath "$3"); fixture=$(realpath "$4")
tests=$(dirname "$(realpath "$0")"); provider=$(realpath "$tests/../../provider")
consumer="$w3/packages/desktop-control"
# Expose the same distribution runtime as the single-window observation, not a mock bus.
set -- bwrap --die-with-parent --new-session --unshare-pid --unshare-net --unshare-ipc --clearenv \
    --ro-bind /usr /usr --symlink usr/bin /bin --symlink usr/lib /lib --symlink usr/lib64 /lib64 \
    --dev /dev --proc /proc --tmpfs /tmp --tmpfs /run --dir /var/lib/xkb --dir /etc \
    --ro-bind /etc/machine-id /etc/machine-id --ro-bind /etc/passwd /etc/passwd --ro-bind /etc/group /etc/group \
    --ro-bind /etc/alternatives /etc/alternatives --ro-bind /etc/fonts /etc/fonts \
    --tmpfs /usr/libexec --tmpfs /usr/share \
    --ro-bind /usr/share/X11 /usr/share/X11 --ro-bind-try /usr/share/xkeyboard-config-2 /usr/share/xkeyboard-config-2 \
    --ro-bind /usr/share/fonts /usr/share/fonts --ro-bind /usr/share/fontconfig /usr/share/fontconfig \
    --ro-bind /usr/share/glib-2.0 /usr/share/glib-2.0 --ro-bind /usr/share/dbus-1/session.conf /usr/share/dbus-1/session.conf
for path in usr/libexec/at-spi-bus-launcher usr/libexec/at-spi2-registryd \
    usr/share/defaults/at-spi2/accessibility.conf usr/share/dbus-1/services/org.a11y.Bus.service \
    usr/share/dbus-1/accessibility-services/org.a11y.atspi.Registry.service; do
    set -- "$@" --ro-bind "$runtime/$path" "/$path"
done
# Use one Cordis runtime for the consumer, DSH tools, W5 and the official exclusive registry.
set -- "$@" --ro-bind "$w3/package.json" /host/package.json --ro-bind "$w3/node_modules" /host/node_modules \
    --ro-bind "$helper" /w5/n06-helper --ro-bind "$fixture" /w5/observation --ro-bind "$tests/host.mjs" /w5/host.mjs
for path in package.json cordis.patch.yml dist node_modules; do
    set -- "$@" --ro-bind "$consumer/$path" "/host/packages/desktop-control/$path"
done
for path in package.json cordis.patch.yml index.mjs safety.mjs image.mjs; do
    set -- "$@" --ro-bind "$provider/$path" "/host/w5-provider/$path"
done
for pkg in dsh-computer-use dsh-brand; do
    set -- "$@" --ro-bind "$provider/node_modules/@deepseek-ai/$pkg" "/host/w5-provider/node_modules/@deepseek-ai/$pkg"
done
exec "$@" --chdir /tmp --cap-drop ALL --setenv PATH /usr/bin:/bin \
    --setenv HOME /tmp/home --setenv DSH_HOME /tmp/home/dsh --setenv XDG_RUNTIME_DIR /run/w5 \
    --setenv XDG_CURRENT_DESKTOP W5-N06 --setenv QT_QPA_PLATFORM xcb --setenv XDG_SESSION_TYPE x11 \
    --setenv LC_ALL C.UTF-8 --setenv GSETTINGS_BACKEND memory --setenv QT_LINUX_ACCESSIBILITY_ALWAYS_ON 1 \
    --setenv W5_PARENT_NET "$(readlink /proc/self/ns/net)" --setenv W5_PARENT_PIDNS "$(readlink /proc/self/ns/pid)" \
    /bin/sh -ec 'umask 077; mkdir -m 700 "$HOME" "$XDG_RUNTIME_DIR"; auth="$XDG_RUNTIME_DIR/Xauthority"; : > "$auth";
        exec xvfb-run -f "$auth" -e /dev/stderr -n 93 -s "-screen 0 800x600x24 -nolisten tcp" \
            dbus-run-session -- /host/node_modules/node/bin/node /w5/host.mjs'

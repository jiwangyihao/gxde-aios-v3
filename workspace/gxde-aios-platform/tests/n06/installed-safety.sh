#!/bin/sh
# sh installed-safety.sh INSTALLED_HOST OWNED_WINDOW AT_SPI_RUNTIME LABWC_RUNTIME
set -eu
[ "$#" -eq 4 ] || { echo 'requires installed host, owned observation fixture, AT-SPI root and private labwc root' >&2; exit 2; }
host=$(realpath "$1"); fixture=$(realpath "$2"); atspi=$(realpath "$3"); lab=$(realpath "$4")
here=$(dirname "$(realpath "$0")"); arch=$(dpkg-architecture -qDEB_HOST_MULTIARCH)
[ -r "$host/gxde-host-runtime.json" ] && [ -x "$fixture" ] && [ -x "$lab/usr/bin/labwc" ] || exit 2
set -- bwrap --die-with-parent --new-session --unshare-all --cap-drop ALL --clearenv \
    --ro-bind /usr /usr --symlink usr/bin /bin --symlink usr/lib /lib --symlink usr/lib64 /lib64 \
    --dev /dev --proc /proc --tmpfs /run --tmpfs /tmp --dir /var/lib/xkb --dir /etc \
    --ro-bind /etc/machine-id /etc/machine-id --ro-bind /etc/passwd /etc/passwd --ro-bind /etc/group /etc/group \
    --ro-bind /etc/fonts /etc/fonts --ro-bind /etc/alternatives /etc/alternatives \
    --tmpfs /usr/libexec --tmpfs /usr/share \
    --ro-bind /usr/share/X11 /usr/share/X11 --ro-bind-try /usr/share/xkeyboard-config-2 /usr/share/xkeyboard-config-2 \
    --ro-bind /usr/share/fonts /usr/share/fonts --ro-bind /usr/share/fontconfig /usr/share/fontconfig \
    --ro-bind /usr/share/glib-2.0 /usr/share/glib-2.0 --ro-bind /usr/share/dbus-1/session.conf /usr/share/dbus-1/session.conf \
    --ro-bind "$host" /installed --ro-bind "$fixture" /fixture/window --ro-bind "$lab" /pkg --ro-bind "$here" /qa
for rel in usr/libexec/at-spi-bus-launcher usr/libexec/at-spi2-registryd usr/share/defaults/at-spi2/accessibility.conf \
    usr/share/dbus-1/services/org.a11y.Bus.service usr/share/dbus-1/accessibility-services/org.a11y.atspi.Registry.service; do
    set -- "$@" --ro-bind "$atspi/$rel" "/$rel"
done
exec "$@" --chdir /tmp --setenv PATH /usr/bin:/bin --setenv HOME /tmp/home --setenv M9_TEST_HOME /tmp/home \
    --setenv DSH_HOME /tmp/home/dsh --setenv DSH_AGENTS_HOME /tmp/home/agents --setenv XDG_RUNTIME_DIR /run/n06 \
    --setenv XDG_CONFIG_HOME /tmp/home/config --setenv XDG_DATA_HOME /tmp/home/data --setenv XDG_CACHE_HOME /tmp/home/cache \
    --setenv XDG_STATE_HOME /tmp/home/state --setenv XDG_CURRENT_DESKTOP labwc --setenv XDG_SESSION_TYPE wayland \
    --setenv QT_QPA_PLATFORM wayland --setenv QT_LINUX_ACCESSIBILITY_ALWAYS_ON 1 --setenv QT_QUICK_BACKEND software \
    --setenv WLR_BACKENDS headless --setenv WLR_HEADLESS_OUTPUTS 1 --setenv WLR_RENDERER pixman \
    --setenv WLR_XWAYLAND /nonexistent --setenv LABWC_UPDATE_ACTIVATION_ENV 0 --setenv GSETTINGS_BACKEND memory \
    --setenv N06_LAB_LIB "/pkg/usr/lib/$arch" --setenv LC_ALL C.UTF-8 --setenv GDK_BACKEND wayland \
    --setenv N06_OUTER_PID "$(readlink /proc/self/ns/pid)" --setenv N06_OUTER_NET "$(readlink /proc/self/ns/net)" \
    --setenv DSH_TELEMETRY_DISABLED 1 --setenv OTEL_SDK_DISABLED true \
    /bin/sh -ec 'umask 077; mkdir -m 700 -p /tmp/config /run/n06 /tmp/home/state /tmp/home/config /tmp/home/data /tmp/home/cache /tmp/home/dsh /tmp/home/agents; : > /tmp/config/autostart; exec dbus-run-session -- /usr/bin/python3 -B /qa/installed-safety-session.py'

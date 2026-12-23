#!/bin/sh
set -eu
probe=$(realpath "$1"); runtime=$(realpath "$2"); op=$3
lib=/pkg/usr/lib/$(dpkg-architecture -qDEB_HOST_MULTIARCH)
case "$op" in select|cancel) ;; *) exit 64 ;; esac
base=$(dirname "$probe")/evidence; mkdir -p "$base"; out=$(mktemp -d "$base/$op.XXXXXX")
here=$(dirname "$(realpath "$0")"); echo "F031 Wayland evidence: $out"
exec bwrap --die-with-parent --new-session --unshare-pid --unshare-ipc --unshare-net --clearenv \
  --ro-bind /usr /usr --symlink usr/bin /bin --symlink usr/lib /lib --symlink usr/lib64 /lib64 \
  --dev /dev --proc /proc --tmpfs /tmp --tmpfs /run --dir /etc --ro-bind /etc/passwd /etc/passwd --ro-bind /etc/group /etc/group \
  --ro-bind /etc/machine-id /etc/machine-id --ro-bind /etc/fonts /etc/fonts --ro-bind /etc/alternatives /etc/alternatives \
  --tmpfs /usr/share/dbus-1/services --ro-bind "$runtime" /pkg --ro-bind "$probe" /probe/client --ro-bind "$here/verify.py" /probe/verify.py \
  --bind "$out" /evidence --chdir /tmp --cap-drop ALL --setenv PATH /pkg/usr/bin:/usr/bin:/bin \
  --setenv LD_LIBRARY_PATH "$lib:$lib/qt6/qml/QtQuick/Controls/Gxde:/pkg/usr/lib" --setenv LC_ALL C.UTF-8 \
  --setenv QML_IMPORT_PATH "$lib/qt6/qml" \
  --setenv HOME /tmp/f031-home --setenv XDG_RUNTIME_DIR /run/f031 --setenv XDG_CONFIG_DIRS /run/f031/empty \
  --setenv XDG_SESSION_TYPE wayland --setenv XDG_CURRENT_DESKTOP W5-F031 --setenv WLR_BACKENDS headless \
  --setenv WLR_RENDERER pixman --setenv WLR_HEADLESS_OUTPUTS 1 --setenv WLR_XWAYLAND /pkg/usr/bin/Xwayland \
  --setenv LABWC_UPDATE_ACTIVATION_ENV 0 --setenv QT_QPA_PLATFORM wayland --setenv QT_QUICK_BACKEND software \
  --setenv QSG_RENDER_LOOP basic --setenv QT_QUICK_CONTROLS_STYLE Fusion --setenv GSETTINGS_BACKEND memory \
  --setenv F031_OUTER_PID "$(readlink /proc/self/ns/pid)" --setenv F031_OUTER_NET "$(readlink /proc/self/ns/net)" \
  sh -ec 'umask 077; mkdir -m 700 -p "$HOME" "$XDG_RUNTIME_DIR/empty" /tmp/compositor; exec dbus-run-session -- /usr/bin/python3 -B /probe/verify.py "$1"' sh "$op"

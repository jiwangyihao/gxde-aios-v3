#!/bin/sh
set -eu
app=$(realpath "$1"); runtime=$(realpath "$2"); kind=$3
case "$kind" in live|cold) ;; *) exit 64 ;; esac
base=$(dirname "$app")/evidence; mkdir -p "$base"; out=$(mktemp -d "$base/$kind.XXXXXX")
here=$(dirname "$(realpath "$0")"); printf 'F051 dual evidence: %s\n' "$out"
exec bwrap --die-with-parent --new-session --unshare-pid --unshare-net --unshare-ipc --clearenv \
  --ro-bind /usr /usr --symlink usr/bin /bin --symlink usr/lib /lib --symlink usr/lib64 /lib64 \
  --proc /proc --dev /dev --tmpfs /tmp --tmpfs /run --dir /etc --ro-bind /etc/fonts /etc/fonts \
  --ro-bind /etc/passwd /etc/passwd --ro-bind /etc/group /etc/group --ro-bind /etc/machine-id /etc/machine-id \
  --ro-bind /etc/alternatives /etc/alternatives --tmpfs /usr/share/dbus-1/services --ro-bind "$runtime" /pkg \
  --ro-bind "$app" /w5/desktop --ro-bind "$here/verify.py" /w5/verify.py --bind "$out" /evidence --chdir /tmp --cap-drop ALL \
  --setenv PATH /pkg/usr/bin:/usr/bin:/bin --setenv LD_LIBRARY_PATH /pkg/usr/lib/"$(dpkg-architecture -qDEB_HOST_MULTIARCH)" \
  --setenv HOME /tmp/f051-home --setenv XDG_RUNTIME_DIR /run/f051 --setenv XDG_CONFIG_DIRS /run/f051/empty \
  --setenv LC_ALL C.UTF-8 --setenv XDG_CURRENT_DESKTOP W5-F051-DUAL --setenv XDG_SESSION_TYPE wayland \
  --setenv WLR_BACKENDS headless --setenv WLR_HEADLESS_OUTPUTS 2 --setenv WLR_RENDERER pixman --setenv WLR_XWAYLAND /pkg/usr/bin/Xwayland \
  --setenv QT_QPA_PLATFORM wayland --setenv QT_QUICK_BACKEND software --setenv QSG_RENDER_LOOP basic \
  --setenv LABWC_UPDATE_ACTIVATION_ENV 0 --setenv GSETTINGS_BACKEND memory --setenv OPENBLAS_NUM_THREADS 1 \
  --setenv F051_OUTER_PID "$(readlink /proc/self/ns/pid)" --setenv F051_OUTER_NET "$(readlink /proc/self/ns/net)" \
  sh -ec 'umask 077; mkdir -m 700 -p "$HOME" "$XDG_RUNTIME_DIR/empty" /tmp/labwc; exec dbus-run-session -- /usr/bin/python3 -B /w5/verify.py "$1"' sh "$kind"

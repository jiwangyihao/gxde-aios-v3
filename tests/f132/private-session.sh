#!/bin/sh
set -eu
app=$(realpath "$1"); receiver=$(realpath "$2"); pointer=$(realpath "$3"); runtime=$(realpath "$4"); base=$5; route=$6; scale=$7
case "$route:$scale" in direct:equal|direct:mixed|grid:equal|grid:mixed) ;; *) exit 64 ;; esac
mkdir -p "$base"; out=$(mktemp -d "$(realpath "$base")/$route-$scale.XXXXXX")
here=$(dirname "$(realpath "$0")"); echo "F132 evidence: $out"
exec bwrap --die-with-parent --new-session --unshare-pid --unshare-ipc --unshare-net --clearenv \
  --ro-bind /usr /usr --symlink usr/bin /bin --symlink usr/lib /lib --symlink usr/lib64 /lib64 \
  --dev /dev --proc /proc --tmpfs /tmp --tmpfs /run --dir /etc --ro-bind /etc/passwd /etc/passwd --ro-bind /etc/group /etc/group \
  --ro-bind /etc/machine-id /etc/machine-id --ro-bind /etc/fonts /etc/fonts --ro-bind /etc/alternatives /etc/alternatives \
  --tmpfs /usr/share/dbus-1/services --ro-bind "$runtime" /pkg --ro-bind "$app" /probe/desktop --ro-bind "$receiver" /probe/receiver \
  --ro-bind "$pointer" /probe/pointer --ro-bind "$here/verify.py" /probe/verify.py \
  --ro-bind "$here/../f051/labwc/verify.py" /probe/pixel_observer.py --bind "$out" /evidence --chdir /tmp --cap-drop ALL \
  --setenv PATH /pkg/usr/bin:/usr/bin:/bin --setenv LD_LIBRARY_PATH /pkg/usr/lib/"$(dpkg-architecture -qDEB_HOST_MULTIARCH)" \
  --setenv HOME /tmp/f132-home --setenv XDG_RUNTIME_DIR /run/f132 --setenv XDG_CONFIG_DIRS /run/f132/empty \
  --setenv LC_ALL C.UTF-8 --setenv QT_QPA_PLATFORM wayland --setenv XDG_SESSION_TYPE wayland --setenv XDG_CURRENT_DESKTOP W5-F132 \
  --setenv LABWC_UPDATE_ACTIVATION_ENV 0 --setenv WLR_BACKENDS headless --setenv WLR_RENDERER pixman --setenv WLR_HEADLESS_OUTPUTS 2 \
  --setenv WLR_XWAYLAND /pkg/usr/bin/Xwayland --setenv QT_QUICK_BACKEND software --setenv QSG_RENDER_LOOP basic \
  --setenv QT_QUICK_CONTROLS_STYLE Fusion --setenv GSETTINGS_BACKEND memory --setenv OPENBLAS_NUM_THREADS 1 \
  --setenv F132_OUTER_PID "$(readlink /proc/self/ns/pid)" --setenv F132_OUTER_NET "$(readlink /proc/self/ns/net)" \
  sh -ec 'umask 077; mkdir -m 700 -p "$HOME" "$XDG_RUNTIME_DIR/empty" /tmp/labwc; exec dbus-run-session -- /usr/bin/python3 -B /probe/verify.py "$1" "$2"' sh "$route" "$scale"

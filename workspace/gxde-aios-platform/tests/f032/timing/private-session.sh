#!/bin/sh
set -eu
clock=$(realpath "$1"); peer=$(realpath "$3"); mode=$5
case "$mode" in timing|settings|calibration) ;; *) exit 64 ;; esac
mkdir -p "$4"; out=$(mktemp -d "$(realpath "$4")/$mode.XXXXXX")
here=$(dirname "$(realpath "$0")"); echo "F032 $mode evidence: $out"
if [ "$mode" = calibration ]; then
  desktop=$peer; runner="$here/calibrate.py"; set --
  sha256sum "$here/clock_peer.cpp" > "$out/inputs.sha256"
else
  bundle=$(realpath "$2"); desktop="$bundle/gxde-aios-desktop"; runner="$here/verify.py"
  (cd "$bundle" && sha256sum --strict --quiet --check SHA256SUMS && cd source && sha256sum --strict --quiet --check ../source.sha256)
  ax="$bundle/source/tests/attachments/desktop.py"; helper="$here/../panel/verify.py"
  sha256sum "$bundle/source.sha256" "$ax" "$helper" > "$out/inputs.sha256"
  set -- --ro-bind "$ax" /w5/desktop.py --ro-bind "$helper" /w5/panel_fixture.py
fi
sha256sum "$desktop" "$peer" "$clock" "$runner" "$here/private-session.sh" "$here/map_clock.cpp" >> "$out/inputs.sha256"
exec bwrap --die-with-parent --new-session --unshare-pid --unshare-net --unshare-ipc --clearenv \
  --ro-bind /usr /usr --symlink usr/bin /bin --symlink usr/lib /lib --symlink usr/lib64 /lib64 \
  --dev /dev --proc /proc --tmpfs /tmp --tmpfs /run --dir /var/lib/xkb --dir /etc \
  --ro-bind /etc/passwd /etc/passwd --ro-bind /etc/group /etc/group --ro-bind /etc/machine-id /etc/machine-id \
  --ro-bind /etc/alternatives /etc/alternatives --ro-bind /etc/fonts /etc/fonts --ro-bind-try /etc/xdg/openbox /etc/xdg/openbox \
  --tmpfs /usr/share/dbus-1/services --ro-bind "$desktop" /w5/desktop --ro-bind "$peer" /w5/drag --ro-bind "$clock" /w5/clock \
  "$@" --ro-bind "$runner" /w5/verify.py --bind "$out" /evidence --chdir /tmp --cap-drop ALL \
  --setenv PATH /usr/bin:/bin --setenv HOME /tmp/f032-home --setenv XDG_RUNTIME_DIR /run/f032 --setenv XDG_CURRENT_DESKTOP W5-F032 \
  --setenv XDG_SESSION_TYPE x11 --setenv QT_QPA_PLATFORM xcb --setenv QT_SCALE_FACTOR 1 --setenv QT_QUICK_BACKEND software \
  --setenv QT_QUICK_CONTROLS_STYLE Fusion --setenv LC_ALL C.UTF-8 --setenv GSETTINGS_BACKEND memory --setenv PYTHONDONTWRITEBYTECODE 1 \
  --setenv F032_CASE "$mode" \
  --setenv F032_OUTER_NET "$(readlink /proc/self/ns/net)" --setenv F032_OUTER_PID "$(readlink /proc/self/ns/pid)" \
  sh -ec 'umask 077; mkdir -m 700 "$HOME" "$XDG_RUNTIME_DIR"; auth="$XDG_RUNTIME_DIR/Xauthority"; : > "$auth";
          exec xvfb-run -n 96 -f "$auth" -e /dev/stderr -s "-screen 0 2000x1200x24 -noreset -nolisten tcp" dbus-run-session -- /usr/bin/python3 -B /w5/verify.py'

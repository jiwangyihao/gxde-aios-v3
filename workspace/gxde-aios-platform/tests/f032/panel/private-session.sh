#!/bin/sh
set -eu
bundle=$(realpath "$1"); peer=$(realpath "$2"); mkdir -p "$3"; out=$(mktemp -d "$(realpath "$3")/panel.XXXXXX")
here=$(dirname "$(realpath "$0")"); echo "F032 panel evidence: $out"
(cd "$bundle" && sha256sum --quiet --check SHA256SUMS && cd source && sha256sum --quiet --check ../source.sha256)
sha256sum "$bundle/gxde-aios-desktop" "$bundle/source.sha256" "$bundle/source/tests/attachments/desktop.py" "$peer" "$here"/verify.py "$here"/private-session.sh > "$out/inputs.sha256"
exec bwrap --die-with-parent --new-session --unshare-pid --unshare-net --unshare-ipc --clearenv \
  --ro-bind /usr /usr --symlink usr/bin /bin --symlink usr/lib /lib --symlink usr/lib64 /lib64 \
  --dev /dev --proc /proc --tmpfs /tmp --tmpfs /run --dir /var/lib/xkb --dir /etc \
  --ro-bind /etc/fonts /etc/fonts --ro-bind /etc/alternatives /etc/alternatives --ro-bind /etc/machine-id /etc/machine-id \
  --ro-bind /etc/passwd /etc/passwd --ro-bind /etc/group /etc/group --ro-bind-try /etc/xdg/openbox /etc/xdg/openbox \
  --tmpfs /usr/share/dbus-1/services --ro-bind "$bundle/gxde-aios-desktop" /w5/desktop --ro-bind "$peer" /w5/drag \
  --ro-bind "$bundle/source/tests/attachments/desktop.py" /w5/desktop.py --ro-bind "$here/verify.py" /w5/verify.py \
  --bind "$out" /evidence --chdir /tmp --cap-drop ALL --setenv PATH /usr/bin:/bin --setenv HOME /tmp/f032-home \
  --setenv XDG_RUNTIME_DIR /run/f032 --setenv XDG_CURRENT_DESKTOP W5-F032 --setenv XDG_SESSION_TYPE x11 --setenv QT_QPA_PLATFORM xcb \
  --setenv QT_SCALE_FACTOR 1 --setenv QT_QUICK_BACKEND software --setenv QT_QUICK_CONTROLS_STYLE Fusion --setenv LC_ALL C.UTF-8 \
  --setenv GSETTINGS_BACKEND memory --setenv PYTHONDONTWRITEBYTECODE 1 --setenv F032_OUTER_PID "$(readlink /proc/self/ns/pid)" \
  --setenv F032_OUTER_NET "$(readlink /proc/self/ns/net)" sh -ec 'umask 077; mkdir -m 700 "$HOME" "$XDG_RUNTIME_DIR";
    auth="$XDG_RUNTIME_DIR/Xauthority"; : > "$auth"; exec xvfb-run -n 96 -f "$auth" -e /dev/stderr -s "-screen 0 2000x1200x24 -noreset -nolisten tcp" dbus-run-session -- /usr/bin/python3 -B /w5/verify.py'

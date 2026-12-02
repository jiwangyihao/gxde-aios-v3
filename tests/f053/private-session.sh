#!/bin/sh
set -eu
server=$(realpath "$1"); client=$(realpath "$2"); base=$(dirname "$server")/evidence
mkdir -p "$base"; out=$(mktemp -d "$base/scale.XXXXXX"); echo "F053 evidence: $out"
rc=0
bwrap --die-with-parent --new-session --unshare-net --unshare-ipc --unshare-pid --clearenv \
  --ro-bind /usr /usr --symlink usr/bin /bin --symlink usr/lib /lib --symlink usr/lib64 /lib64 \
  --dev /dev --proc /proc --tmpfs /tmp --tmpfs /run --dir /var/lib/xkb --dir /etc \
  --ro-bind /etc/fonts /etc/fonts --ro-bind /etc/alternatives /etc/alternatives --ro-bind /etc/machine-id /etc/machine-id \
  --ro-bind /etc/passwd /etc/passwd --ro-bind /etc/group /etc/group --tmpfs /usr/share/dbus-1/services \
  --ro-bind "$server" /probe/display --ro-bind "$client" /probe/desktop --bind "$out" /evidence --chdir /tmp --cap-drop ALL \
  --setenv PATH /usr/bin:/bin --setenv HOME /tmp/f053-home --setenv XDG_RUNTIME_DIR /run/f053 \
  --setenv XDG_CURRENT_DESKTOP W5-F053 --setenv XDG_DATA_DIRS /run/f053/empty --setenv LC_ALL C.UTF-8 \
  --setenv QT_QPA_PLATFORM xcb --setenv QT_QUICK_BACKEND software --setenv QSG_RENDER_LOOP basic --setenv LIBGL_ALWAYS_SOFTWARE 1 \
  --setenv F053_OUTER_PID "$(readlink /proc/self/ns/pid)" --setenv F053_OUTER_NET "$(readlink /proc/self/ns/net)" \
  sh -ec 'umask 077; mkdir -m 700 "$HOME" "$XDG_RUNTIME_DIR" "$XDG_RUNTIME_DIR/empty"; exec xvfb-run -n 93 -e /dev/stderr -s "-screen 0 2560x1800x24 -nolisten tcp" dbus-run-session -- /probe/display' \
  > "$out/events.jsonl" 2> "$out/session.log" || rc=$?
cat "$out/events.jsonl"; if [ "$rc" -ne 0 ]; then cat "$out/session.log" >&2; fi; exit "$rc"

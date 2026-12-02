#!/bin/sh
set -eu
mode=$1; client=$(realpath "$2"); dir=$(dirname "$(realpath "$0")"); base=$(dirname "$client")/evidence
mkdir -p "$base"; out=$(mktemp -d "$base/$mode.XXXXXX"); printf 'F021 evidence: %s\n' "$out"
case "$mode" in
    status) test "$#" -eq 2; set -- ;;
    real) test "$#" -eq 3; dunst=$(realpath "$3"); test -x "$dunst"; sha256sum "$dunst" > "$out/service.sha256"; set -- --ro-bind "$dunst" /w5/dunst ;;
    *) exit 64 ;;
esac
exec bwrap --die-with-parent --new-session --unshare-pid --unshare-net --unshare-ipc --clearenv \
    --ro-bind /usr /usr --symlink usr/bin /bin --symlink usr/lib /lib --symlink usr/lib64 /lib64 \
    --dev /dev --proc /proc --tmpfs /tmp --tmpfs /run --dir /var/lib/xkb --dir /etc \
    --ro-bind /etc/alternatives /etc/alternatives --ro-bind /etc/fonts /etc/fonts --ro-bind /etc/machine-id /etc/machine-id \
    --ro-bind /etc/passwd /etc/passwd --ro-bind /etc/group /etc/group --tmpfs /usr/share/dbus-1/services \
    --ro-bind "$client" /w5/client --ro-bind "$dir/verify.py" /w5/verify.py "$@" --bind "$out" /evidence \
    --chdir /tmp --cap-drop ALL --setenv HOME /tmp/f021-home --setenv XDG_RUNTIME_DIR /run/f021 \
    --setenv PATH /usr/bin:/bin --setenv LC_ALL C.UTF-8 --setenv QT_QPA_PLATFORM xcb --setenv QT_SCALE_FACTOR 1 \
    --setenv XDG_CURRENT_DESKTOP W5-F021 --setenv XDG_SESSION_TYPE x11 --setenv PYTHONDONTWRITEBYTECODE 1 \
    --setenv DBUS_SYSTEM_BUS_ADDRESS unix:path=/run/f021/no-system-bus \
    --setenv F021_OUTER_PID "$(readlink /proc/self/ns/pid)" --setenv F021_OUTER_NET "$(readlink /proc/self/ns/net)" \
    /bin/sh -ec 'umask 077; mkdir -m 700 "$HOME" "$XDG_RUNTIME_DIR"; auth="$XDG_RUNTIME_DIR/Xauthority"; : > "$auth";
       exec xvfb-run -n 95 -f "$auth" -e /dev/stderr -s "-screen 0 1000x700x24 -nolisten tcp" \
         dbus-run-session -- /usr/bin/python3 /w5/verify.py "$1"' sh "$mode"

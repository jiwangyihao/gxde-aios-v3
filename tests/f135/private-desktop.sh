#!/bin/sh
set -eu
source=$(realpath "$1"); sink=$(realpath "$2"); probe=$(realpath "$3"); mode=$4
shift 4
case "$mode" in
    x11) case "$#:${1-}" in 0:*|1:viaPortalHandle:cancel|1:viaPortalHandle:reject-enter|1:viaPortalHandle:reject-drop|1:viaPortalHandle:accept-pinned|1:viaPortalHandle:accept-unpinned) ;; *) exit 2 ;; esac ;;
    wayland) case "$#:${1-}" in 0:*|1:accept-pinned) ;; *) exit 2 ;; esac ;;
    touch-cancel|touch-release|touch-after-cancel) test "$#" -eq 0 || exit 2; set -- "$mode" ;;
    *) exit 2 ;;
esac
# Never overwrite another verified landing or mix an older case with a new run.
base=$(dirname "$probe")/evidence
mkdir -p "$base"
art=$(mktemp -d "$base/$mode.XXXXXX")
case "$mode" in touch-*) label=F133 ;; *) label=F135 ;; esac
printf '%s evidence: %s\n' "$label" "$art"
exec bwrap --die-with-parent --new-session --unshare-pid --unshare-net --unshare-ipc --clearenv \
    --ro-bind /usr /usr --symlink usr/bin /bin --symlink usr/lib /lib --symlink usr/lib64 /lib64 \
    --dev /dev --proc /proc --tmpfs /tmp --tmpfs /run --dir /var/lib/xkb --dir /etc \
    --ro-bind /etc/machine-id /etc/machine-id --ro-bind /etc/passwd /etc/passwd --ro-bind /etc/group /etc/group \
    --ro-bind /etc/alternatives /etc/alternatives --ro-bind /etc/fonts /etc/fonts --tmpfs /usr/share/dbus-1/services \
    --ro-bind "$source" /w5/source --ro-bind "$sink" /w5/sink --ro-bind "$probe" /w5/probe --bind "$art" /evidence --chdir /tmp --cap-drop ALL \
    --setenv PATH /usr/bin:/bin --setenv HOME /tmp/f135-home --setenv XDG_RUNTIME_DIR /run/f135 \
    --setenv XDG_DATA_DIRS /run/f135/empty-share --setenv GSETTINGS_BACKEND memory --setenv XDG_CURRENT_DESKTOP W5-F135 \
    --setenv QT_QPA_PLATFORM xcb --setenv QT_QUICK_BACKEND software --setenv QT_QUICK_CONTROLS_STYLE Fusion --setenv QT_SCALE_FACTOR 1 --setenv LC_ALL C.UTF-8 \
    --setenv F135_OUTER_NET "$(readlink /proc/self/ns/net)" --setenv F135_OUTER_PID "$(readlink /proc/self/ns/pid)" \
    /bin/sh -ec '
        umask 077; mkdir -m 700 "$HOME" "$XDG_RUNTIME_DIR" "$XDG_RUNTIME_DIR/empty-share"
        auth="$XDG_RUNTIME_DIR/Xauthority"; : > "$auth"
        exec xvfb-run -f "$auth" -n 98 -e /dev/stderr -s "-screen 0 1680x960x24 -nolisten tcp" dbus-run-session -- /w5/probe "$@"
    ' sh "$@"

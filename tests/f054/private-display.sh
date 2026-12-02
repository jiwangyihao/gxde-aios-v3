#!/bin/sh
# Only the selected binary and its own evidence directory are exposed. No display,
# user theme files, wallpaper, session services, GPU/input devices, or network from the login session.
set -eu
exe=$(realpath "$1"); mode=$2
evidence=$(dirname "$exe")/artifacts/$mode
compare=0
case "$mode" in
    system|host-light|host-dark|material) ;;
    compare-system) mode=system; compare=1 ;;
    *) exit 2 ;;
esac
mkdir -p "$evidence"
screens='-screen 0 1360x900x24'
if [ "$mode" = material ]; then screens="$screens -screen 1 640x480x24"; fi
exec bwrap --die-with-parent --new-session --unshare-pid --unshare-net --unshare-ipc --clearenv \
    --ro-bind /usr /usr --symlink usr/bin /bin --symlink usr/lib /lib --symlink usr/lib64 /lib64 \
    --dev /dev --proc /proc --tmpfs /tmp --tmpfs /run --dir /var/lib/xkb --dir /etc \
    --ro-bind /etc/alternatives /etc/alternatives --ro-bind /etc/fonts /etc/fonts --ro-bind /etc/machine-id /etc/machine-id \
    --ro-bind /etc/passwd /etc/passwd --ro-bind /etc/group /etc/group --tmpfs /usr/share/dbus-1/services \
    --tmpfs /usr/share/glib-2.0/schemas --ro-bind "$exe" /w5/f054 --bind "$evidence" /evidence --chdir /tmp --cap-drop ALL \
    --setenv PATH /usr/bin:/bin --setenv HOME /tmp/f054-home --setenv XDG_RUNTIME_DIR /run/f054 \
    --setenv XDG_DATA_DIRS /run/f054/empty-share --setenv GSETTINGS_BACKEND memory --setenv XDG_SESSION_TYPE x11 \
    --setenv XDG_CURRENT_DESKTOP W5-F054 --setenv QT_QPA_PLATFORM xcb --setenv QT_SCALE_FACTOR 1 \
    --setenv QT_QUICK_BACKEND software --setenv QT_QUICK_CONTROLS_STYLE Fusion --setenv LC_ALL C.UTF-8 \
    --setenv F054_PARENT_NET "$(readlink /proc/self/ns/net)" --setenv F054_PARENT_PID "$(readlink /proc/self/ns/pid)" --setenv F054_MODE "$mode" \
    --setenv F054_SCREENS "$screens" --setenv F054_COMPARE_SYSTEM "$compare" \
    /bin/sh -ec '
        umask 077
        mkdir -m 700 "$HOME" "$XDG_RUNTIME_DIR" "$XDG_RUNTIME_DIR/empty-share"
        # Owned by this private tmpfs. Do not let a second temporary-directory cleanup mask the test exit status.
        auth="$XDG_RUNTIME_DIR/Xauthority"
        : > "$auth"
        exec xvfb-run -f "$auth" -n 97 -e /dev/stderr -s "$F054_SCREENS -nolisten tcp" dbus-run-session -- /w5/f054
    '

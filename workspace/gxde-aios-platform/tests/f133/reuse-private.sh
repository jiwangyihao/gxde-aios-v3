#!/bin/sh
# The only input device is the private parent seat. Do not pass display, input
# nodes, a session bus, or a home directory from the invoking environment.
set -eu
[ "$#" -eq 6 ] || exit 64
umask 077
parent=$(realpath "$1"); source=$(realpath "$2"); sink=$(realpath "$3")
kwin=$(realpath "$4"); wlr=$(realpath "$5"); outroot=$(realpath -m "$6")
mkdir -p "$outroot"
out=$(mktemp -d "$outroot/native-reuse.XXXXXX"); here=$(dirname "$(realpath "$0")")
plugins=$(realpath "${GXDE_PORTAL_TEST_RUNTIME:-$here/../../../gxde-aios-plugins}")
printf 'F133 evidence: %s\n' "$out"
arch=$(dpkg-architecture -qDEB_HOST_MULTIARCH)
rc=0
bwrap --die-with-parent --new-session --unshare-pid --unshare-net --unshare-ipc --unshare-uts --clearenv \
    --ro-bind "$plugins" /plugins --setenv GXDE_PORTAL_TEST_RUNTIME /plugins \
    --ro-bind /usr /usr --symlink usr/bin /bin --symlink usr/lib /lib --symlink usr/lib64 /lib64 \
    --dev /dev --proc /proc --tmpfs /tmp --tmpfs /run --dir /etc --ro-bind /etc/alternatives /etc/alternatives \
    --ro-bind /etc/fonts /etc/fonts --ro-bind /etc/machine-id /etc/machine-id --ro-bind /etc/passwd /etc/passwd --ro-bind /etc/group /etc/group \
    --tmpfs /usr/share/dbus-1/services --tmpfs /usr/share/dbus-1/system-services \
    --ro-bind "$kwin" /kwin --ro-bind "$wlr" /wlr --ro-bind "$parent" /w5/parent --ro-bind "$source" /w5/source --ro-bind "$sink" /w5/sink \
    --ro-bind "$here/reuse-session.py" /w5/reuse-session.py --ro-bind "$here/reuse-audit.py" /w5/reuse_audit.py --bind "$out" /evidence \
    --chdir /tmp --cap-drop ALL --setenv PATH /usr/bin:/bin --setenv F133_ARCH "$arch" --setenv LANG C.UTF-8 \
    --setenv HOME /tmp/f135-home --setenv DSH_HOME /tmp/f135-home/dsh --setenv XDG_RUNTIME_DIR /run/f135 \
    --setenv XDG_CONFIG_HOME /tmp/f135-home/config --setenv XDG_CACHE_HOME /tmp/f135-home/cache --setenv XDG_DATA_HOME /tmp/f135-home/data \
    --setenv XDG_STATE_HOME /tmp/f135-home/state --setenv XDG_CONFIG_DIRS /tmp/f135-home/empty --setenv XDG_CURRENT_DESKTOP W5-F135 \
    --setenv QT_QUICK_BACKEND software --setenv QT_SCALE_FACTOR 1 --setenv QT_QUICK_CONTROLS_STYLE Fusion --setenv QT_ACCESSIBILITY 0 \
    --setenv F135_OUTER_PID "$(readlink /proc/self/ns/pid)" --setenv F135_OUTER_NET "$(readlink /proc/self/ns/net)" \
    --setenv F133_OUTER_MNT "$(readlink /proc/self/ns/mnt)" --setenv F133_OUTER_IPC "$(readlink /proc/self/ns/ipc)" \
    /usr/bin/python3 -B /w5/reuse-session.py > "$out/session.stdout" 2> "$out/session.stderr" || rc=$?
printf '%s\n' "$rc" > "$out/exit-code"
if [ "$rc" -ne 0 ]; then cat "$out/session.stderr" >&2; fi
exit "$rc"

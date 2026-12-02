#!/bin/sh
# Only private X, buses and loopback; no native window service, alternate WM, or login resources.
set -eu
probe=$(realpath "$1"); bundle=$(realpath "$2"); w3=$(realpath "$3"); tests=$(dirname "$(realpath "$0")")
source="$bundle/source/tests/attachments/desktop.py"; base=$(dirname "$probe")/evidence
mkdir -p "$base"; out=$(mktemp -d "$base/run.XXXXXX"); printf 'F058 evidence: %s\n' "$out"
(cd "$bundle" && sha256sum --strict --check SHA256SUMS && cd source && sha256sum --strict --quiet --check ../source.sha256) > "$out/input-check.log"
(cd "$bundle" && sha256sum gxde-aios-desktop source.sha256) > "$out/desktop.sha256"
(cd "$w3" && sha256sum test/portal-host.mjs scripts/local-profile.mjs) > "$out/receiver.sha256"
exec bwrap --die-with-parent --new-session --unshare-pid --unshare-net --unshare-ipc --clearenv \
    --ro-bind /usr /usr --symlink usr/bin /bin --symlink usr/lib /lib --symlink usr/lib64 /lib64 \
    --dev /dev --proc /proc --tmpfs /tmp --tmpfs /run --dir /var/lib/xkb --dir /etc \
    --symlink /usr/share/zoneinfo/Etc/UTC /etc/localtime --setenv TZ UTC \
    --ro-bind /etc/machine-id /etc/machine-id --ro-bind /etc/passwd /etc/passwd --ro-bind /etc/group /etc/group \
    --ro-bind /etc/fonts /etc/fonts --ro-bind /etc/alternatives /etc/alternatives --tmpfs /usr/share/dbus-1/services \
    --ro-bind "$probe" /w5/witness --ro-bind "$bundle/gxde-aios-desktop" /w5/desktop --ro-bind "$source" /w5/qt/desktop.py \
    --ro-bind "$tests/verify.py" /w5/verify.py --ro-bind "$w3/package.json" /w3/package.json \
    --ro-bind "$w3/packages" /w3/packages --ro-bind "$w3/node_modules" /w3/node_modules \
    --ro-bind "$w3/test/portal-host.mjs" /w3/test/portal-host.mjs --ro-bind "$tests/observe-host.mjs" /w5/observe-host.mjs \
    --ro-bind "$w3/scripts/local-profile.mjs" /w3/scripts/local-profile.mjs --bind "$out" /evidence \
    --chdir /tmp --cap-drop ALL --setenv PATH /usr/bin:/bin --setenv HOME /tmp/f058-home --setenv XDG_RUNTIME_DIR /run/f058 \
    --setenv XDG_SESSION_TYPE x11 --setenv XDG_CURRENT_DESKTOP W5-F058 --setenv QT_QPA_PLATFORM xcb --setenv QT_SCALE_FACTOR 1 \
    --setenv QT_QUICK_BACKEND software --setenv QT_QUICK_CONTROLS_STYLE Fusion --setenv LC_ALL C.UTF-8 \
    --setenv GSETTINGS_BACKEND memory --setenv PYTHONDONTWRITEBYTECODE 1 --setenv CI 1 --setenv DSH_TELEMETRY_DISABLED 1 \
    --setenv F058_OUTER_NET "$(readlink /proc/self/ns/net)" --setenv F058_OUTER_PID "$(readlink /proc/self/ns/pid)" \
    /bin/sh -ec 'umask 077; mkdir -m 700 "$HOME" "$XDG_RUNTIME_DIR"; auth="$XDG_RUNTIME_DIR/Xauthority"; : > "$auth";
        exec xvfb-run -f "$auth" -e /dev/stderr -n 94 -s "-screen 0 1800x1160x24 -dpi 96 -noreset -nolisten tcp" \
            dbus-run-session -- /usr/bin/python3 /w5/verify.py'

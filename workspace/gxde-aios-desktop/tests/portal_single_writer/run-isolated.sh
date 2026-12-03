#!/usr/bin/env bash
# Standalone W3 proof; consumes existing build targets, never builds or modifies a profile in the checkout.
set -euo pipefail
umask 077
here=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
if [[ ${1:-} == --inside ]]; then
    [[ $# == 1 && $HOME == /mnt/profile/home && $DSH_HOME == /mnt/profile/dsh ]]
    for ns in net mnt pid; do key=W3_OUTER_${ns^^}; [[ $(readlink /proc/self/ns/"$ns") != "${!key}" ]]; done
    mkdir -p -m 700 "$HOME" "$DSH_HOME" "$DSH_AGENTS_HOME" "$XDG_CONFIG_HOME" "$XDG_DATA_HOME" \
        "$XDG_STATE_HOME" "$XDG_CACHE_HOME" "$XDG_RUNTIME_DIR" "$TMPDIR" /mnt/profile/host /mnt/profile/x11
    exec dbus-run-session -- timeout --signal=TERM --kill-after=8s 240s /usr/bin/python3 -B "$here/desktop.py"
fi
usage() {
    printf 'Usage: bash %s --app BUILD/gxde-aios-desktop --source BUILD/tests/portal_drag_source --runtime RUNTIME --artifacts EVIDENCE_DIR\n' "$0" >&2
    exit 2
}
[[ $# == 8 ]] || usage
app= source= runtime= artifacts=
while [[ $# -gt 0 ]]; do
    case $1 in
        --app) app=$(realpath -e "$2") ;;
        --source) source=$(realpath -e "$2") ;;
        --runtime) runtime=$(realpath -e "$2") ;;
        --artifacts) artifacts=$(realpath -e "$2") ;;
        *) usage ;;
    esac
    shift 2
done
[[ -x $app && -x $source && -d $artifacts && -d $runtime/node_modules ]] || usage
[[ -x $runtime/node_modules/node/bin/node && -f $runtime/node_modules/@deepseek-ai/dsh/lib/bin.js ]] || usage
for tool in bwrap dbus-run-session dbus-daemon Xvfb openbox xdotool xdpyinfo xwininfo xprop timeout; do command -v "$tool" >/dev/null; done
source_root=$(cd "$here/../../.." && pwd -P)
output=$(mktemp -d "$artifacts/w3-portal-single-writer-XXXXXXXX")
printf '%s\n' "$output"
set +e
bwrap --die-with-parent --new-session --unshare-all --clearenv \
    --ro-bind /usr /usr --symlink usr/bin /bin --symlink usr/sbin /sbin --symlink usr/lib /lib --symlink usr/lib64 /lib64 \
    --ro-bind /etc /etc --proc /proc --dev /dev --tmpfs /dev/shm --tmpfs /tmp --tmpfs /run --tmpfs /mnt \
    --ro-bind "$source_root" /mnt/source --ro-bind "$runtime" /mnt/runtime \
    --ro-bind "$(dirname "$app")" /mnt/qt --ro-bind "$(dirname "$source")" /mnt/helpers \
    --bind "$output" /mnt/evidence --dir /mnt/profile --dir /mnt/tmp --chdir /mnt/profile \
    --setenv PATH /mnt/runtime/node_modules/node/bin:/usr/bin:/bin --setenv LANG C.UTF-8 --setenv LC_ALL C.UTF-8 \
    --setenv HOME /mnt/profile/home --setenv USERPROFILE /mnt/profile/home \
    --setenv DSH_HOME /mnt/profile/dsh --setenv DSH_AGENTS_HOME /mnt/profile/agents --setenv TMPDIR /mnt/tmp \
    --setenv XDG_RUNTIME_DIR /mnt/profile/run --setenv XDG_CONFIG_HOME /mnt/profile/config \
    --setenv XDG_CACHE_HOME /mnt/profile/cache --setenv XDG_STATE_HOME /mnt/profile/state --setenv XDG_DATA_HOME /mnt/profile/data \
    --setenv W3_APP "/mnt/qt/$(basename "$app")" --setenv W3_CLIPBOARD "/mnt/helpers/$(basename "$source")" \
    --setenv GXDE_DSH_NODE /mnt/runtime/node_modules/node/bin/node \
    --setenv GXDE_DSH_CLI /mnt/runtime/node_modules/@deepseek-ai/dsh/lib/bin.js \
    --setenv W3_OUTER_NET "$(readlink /proc/self/ns/net)" --setenv W3_OUTER_MNT "$(readlink /proc/self/ns/mnt)" \
    --setenv W3_OUTER_PID "$(readlink /proc/self/ns/pid)" --setenv QT_QPA_PLATFORM xcb --setenv QT_SCALE_FACTOR 1 \
    --setenv QT_QUICK_BACKEND software --setenv QT_QUICK_CONTROLS_STYLE Fusion --setenv QT_ACCESSIBILITY 1 \
    --setenv QT_LINUX_ACCESSIBILITY_ALWAYS_ON 1 --setenv GTK_USE_PORTAL 0 --setenv NO_PROXY localhost,127.0.0.1 \
    --setenv DBUS_SYSTEM_BUS_ADDRESS unix:path=/run/no-w3-system-bus --setenv DSH_TELEMETRY_DISABLED 1 \
    --setenv OTEL_SDK_DISABLED true --setenv PYTHONDONTWRITEBYTECODE 1 \
    -- /bin/bash /mnt/source/gxde-aios-desktop/tests/portal_single_writer/run-isolated.sh --inside \
    >"$output/launcher.stdout" 2>"$output/launcher.stderr"
code=$?
printf '%d\n' "$code" >"$output/launcher.exit"
printf 'W3 Portal single writer: exit=%d evidence=%s\n' "$code" "$output"
exit "$code"

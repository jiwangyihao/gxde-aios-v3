#!/usr/bin/env bash
# F123 only. Run after integration; no build, browser, personal profile, or native-log edits.
set -euo pipefail
umask 077
here=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
: "${M9_LANE:?}" "${M9_EVIDENCE:?}" "${M9_TEST_HOME:?}"
export F123_SOURCE_ROOT=${F123_SOURCE_ROOT:-$(cd "$here/../../.." && pwd -P)}
export F123_BUILD_ROOT=${F123_BUILD_ROOT:-$M9_LANE/build/F123-861402b4}
[[ "$here" == "$F123_SOURCE_ROOT/gxde-aios-desktop/tests/message_versions" ]]
[[ "$M9_TEST_HOME" == "$M9_LANE/profile/home" ]]
[[ "$F123_BUILD_ROOT" == "$M9_LANE/build/F123-861402b4" ]]
cd "$here"

if [[ ${1:-} == --namespace ]]; then
    [[ $(readlink /proc/self/ns/net) != "$F123_OUTER_NET" ]]
    [[ $(readlink /proc/self/ns/mnt) != "$F123_OUTER_MNT" ]]
    [[ $(readlink /proc/self/ns/pid) != "$F123_OUTER_PID" ]]
    mount --make-rprivate /
    # Hide, never read/copy/delete, any earlier profile or temporary directory.
    mount -t tmpfs -o mode=0700,nosuid,nodev tmpfs "$M9_LANE/profile"
    mount -t tmpfs -o mode=0700,nosuid,nodev tmpfs "$M9_LANE/tmp"
    mount -t tmpfs -o mode=1777,nosuid,nodev tmpfs /tmp
    export HOME="$M9_TEST_HOME" USERPROFILE="$M9_TEST_HOME"
    export DSH_HOME="$M9_LANE/profile/dsh" DSH_AGENTS_HOME="$M9_LANE/profile/agents"
    export F123_STATE="$M9_LANE/profile/f123" TMPDIR="$M9_LANE/tmp/t"
    export XDG_CONFIG_HOME="$HOME/config" XDG_DATA_HOME="$HOME/data" XDG_CACHE_HOME="$HOME/cache"
    export XDG_RUNTIME_DIR="$M9_LANE/tmp/runtime"
    mkdir -m 700 "$HOME" "$DSH_HOME" "$DSH_AGENTS_HOME" "$F123_STATE" "$TMPDIR" \
        "$XDG_CONFIG_HOME" "$XDG_DATA_HOME" "$XDG_CACHE_HOME" "$XDG_RUNTIME_DIR"
    ip link set lo up
    set +e
    dbus-run-session -- xvfb-run -a -e "$F123_RUN/xvfb.stderr" \
        -s '-screen 0 1600x1000x24 -nolisten tcp -noreset -dpi 96' \
        /usr/bin/python3 -B "$here/desktop.py"
    code=$?
    printf '{"process":"dbus-run-session/xvfb-run","exitCode":%d}\n' "$code" >> "$F123_RUN/launcher-exits.jsonl"
    exit "$code"
fi
[[ $# == 0 ]]
for executable in unshare mount ip dbus-run-session xvfb-run Xvfb xauth openbox xdotool xwininfo xprop dbus-daemon strace; do
    command -v "$executable" >/dev/null
done
[[ -d "$M9_LANE/profile" && -d "$M9_LANE/tmp" ]]
[[ -x "$F123_BUILD_ROOT/desktop/gxde-aios-desktop" && -x "$M9_LANE/deps/node_modules/node/bin/node" ]]
mkdir -p -m 700 "$M9_EVIDENCE/F123"
export F123_RUN
F123_RUN=$(mktemp -d "$M9_EVIDENCE/F123/run-$(date -u +%Y%m%dT%H%M%SZ)-XXXXXXXX")
export F123_OUTER_NET=$(readlink /proc/self/ns/net)
export F123_OUTER_MNT=$(readlink /proc/self/ns/mnt)
export F123_OUTER_PID=$(readlink /proc/self/ns/pid)
printf '%s\n' "$F123_RUN"
set +e
# Process-only tracing records the actual exits of Xvfb, private buses and every
# test-owned child as well as the wrapper; environment values are not expanded.
strace -f -qq -e trace=process -e signal=none -o "$F123_RUN/process-exits.strace" \
    env -i PATH=/usr/bin:/bin LANG=C.UTF-8 LC_ALL=C.UTF-8 \
    M9_LANE="$M9_LANE" M9_EVIDENCE="$M9_EVIDENCE" M9_TEST_HOME="$M9_TEST_HOME" \
    F123_SOURCE_ROOT="$F123_SOURCE_ROOT" F123_BUILD_ROOT="$F123_BUILD_ROOT" F123_RUN="$F123_RUN" \
    F123_OUTER_NET="$F123_OUTER_NET" F123_OUTER_MNT="$F123_OUTER_MNT" F123_OUTER_PID="$F123_OUTER_PID" \
    QT_QPA_PLATFORM=xcb QT_QUICK_BACKEND=software QT_QUICK_CONTROLS_STYLE=Fusion \
    QT_SCALE_FACTOR=1 QT_LINUX_ACCESSIBILITY_ALWAYS_ON=1 QT_ACCESSIBILITY=1 \
    DBUS_SYSTEM_BUS_ADDRESS=unix:path=/nonexistent-f123-system-bus \
    DSH_TELEMETRY_DISABLED=1 OTEL_SDK_DISABLED=true CHOKIDAR_USEPOLLING=true \
    PYTHONDONTWRITEBYTECODE=1 GTK_USE_PORTAL=0 \
    unshare --user --map-root-user --mount --net --pid --fork --mount-proc \
    /bin/bash "$here/run-isolated.sh" --namespace >"$F123_RUN/launcher.stdout" 2>"$F123_RUN/launcher.stderr"
code=$?
printf '{"process":"isolated-test","exitCode":%d}\n' "$code" >> "$F123_RUN/launcher-exits.jsonl"
printf 'F123 exit=%d evidence=%s\n' "$code" "$F123_RUN"
exit "$code"

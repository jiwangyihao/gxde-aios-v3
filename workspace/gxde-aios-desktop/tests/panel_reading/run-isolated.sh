#!/usr/bin/env bash
# One installed actor, stock Host, original Usage source, and a private test panel.
set -euo pipefail
umask 077
witness=window.py
if [[ ${1:-} == --shutdown-only ]]; then witness=shutdown_check.py; shift; fi
if [[ $# != 6 ]]; then
    printf 'Usage: %s [--shutdown-only] INSTALLED_APP HOST_RUNTIME USAGE_PLUGIN GX_QML_ROOT BERNESE_SONAME ARTIFACT_ROOT\n' "$0" >&2
    exit 2
fi
app=$(realpath -e -- "$1")
host=$(realpath -e -- "$2")
usage=$(realpath -e -- "$3")
gx=$(realpath -e -- "$4/QtQuick/Controls/Gxde")
lib=$(realpath -e -- "$5")
soname=$(basename -- "$5")
tests=$(realpath -e -- "$(dirname -- "$0")/..")
[[ -f $app && -x $app && -d $host && -d $usage && -f $lib ]]
[[ -x $host/node_modules/node/bin/node && -f $usage/package.json && -f $usage/lib/index.js ]]
[[ -f $tests/panel_reading/host.mjs && -f $tests/panel_reading/window.py ]]
mkdir -p -- "$6"
receipt=$(mktemp -d -- "$(realpath -e -- "$6")/panel-reading-XXXXXXXX")
printf 'Private panel-reading receipt: %s\n' "$receipt"
seat=(bwrap --die-with-parent --new-session --unshare-all --cap-drop ALL --clearenv)
for path in /usr /bin /sbin /lib /lib64; do
    if [[ -L $path ]]; then
        seat+=(--symlink "$(readlink -- "$path")" "$path")
    elif [[ -d $path ]]; then
        seat+=(--ro-bind "$path" "$path")
    fi
done
seat+=(--dir /etc)
for path in /etc/ld.so.cache /etc/fonts /etc/X11 /etc/dbus-1 /etc/passwd /etc/group /etc/localtime; do
    if [[ -e $path ]]; then seat+=(--ro-bind "$(realpath -e -- "$path")" "$path"); fi
done
seat+=(--proc /proc --dev /dev --tmpfs /dev/shm --tmpfs /tmp --tmpfs /run
       --tmpfs /work --chmod 0700 /work --tmpfs /mnt
       --ro-bind "$app" /app/desktop --ro-bind "$usage" /usage
       --ro-bind "$gx" /gx/qml/QtQuick/Controls/Gxde --ro-bind "$lib" "/gx/lib/$soname"
       --ro-bind "$tests/panel_reading" /tests/panel_reading
       --ro-bind "$tests/attachments/desktop.py" /tests/attachments/desktop.py
       --bind "$receipt" /receipts)
for file in balance_x11.py balance_observation.py balance_refresh.py; do
    seat+=(--ro-bind "$tests/$file" "/tests/$file")
done
# Mount code only, never a pre-existing Host HOME, account store, cache, or profile.
for member in scripts packages node_modules package.json gxde-host-runtime.json bin/gxde-computer-use; do
    if [[ -e $host/$member ]]; then seat+=(--ro-bind "$host/$member" "/runtime/$member"); fi
done
for ns in net mnt pid; do
    seat+=(--setenv "GXDE_DISTRIBUTION_OUTER_${ns^^}" "$(readlink "/proc/self/ns/$ns")")
done
seat+=(--chdir /work --setenv PATH /usr/bin:/bin --setenv M9_LANE /mnt
       --setenv HOME /work/home --setenv M9_TEST_HOME /work/home --setenv USERPROFILE /work/home
       --setenv TMPDIR /tmp --setenv XDG_RUNTIME_DIR /work/run --setenv XDG_CONFIG_HOME /work/config
       --setenv XDG_DATA_HOME /work/data --setenv XDG_STATE_HOME /work/state --setenv XDG_CACHE_HOME /work/cache
       --setenv LANG C.UTF-8 --setenv LC_ALL C.UTF-8 --setenv QT_QPA_PLATFORM xcb
       --setenv QT_QUICK_BACKEND software --setenv QML_IMPORT_PATH /gx/qml
       --setenv LD_LIBRARY_PATH /gx/lib:/gx/qml/QtQuick/Controls/Gxde
       --setenv QT_LINUX_ACCESSIBILITY_ALWAYS_ON 1 --setenv QT_ACCESSIBILITY 1 --setenv GTK_USE_PORTAL 0
       --setenv DSH_TELEMETRY_DISABLED 1 --setenv OTEL_SDK_DISABLED true
       --setenv DBUS_SYSTEM_BUS_ADDRESS unix:path=/run/no-system-bus)
rc=0
timeout --signal=TERM --kill-after=8s 250s "${seat[@]}" -- /bin/sh -ec '
    umask 077
    mkdir -m700 /work/home /work/run /work/data /work/config /work/state /work/cache /work/host
    mkdir -m1777 /tmp/.X11-unix
    exec dbus-run-session -- /usr/bin/python3 -B "/tests/panel_reading/$1"
' panel-reading "$witness" >"$receipt/result.json" 2>/dev/null || rc=$?
if [[ ! -s $receipt/result.json ]]; then
    printf '{"schemaVersion":1,"passed":false,"stage":"isolated-launch-or-deadline","launcherExit":%s}\n' "$rc" >"$receipt/result.json"
fi
exit "$rc"

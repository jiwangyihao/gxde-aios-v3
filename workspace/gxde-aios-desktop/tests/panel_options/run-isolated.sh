#!/usr/bin/env bash
# Installed option controls; only the test seat, its profile and its receipts are writable.
set -euo pipefail
umask 077
if [[ $# != 5 ]]; then
    printf 'Usage: %s INSTALLED_APP HOST_ROOT GX_QML_ROOT BERNESE_SONAME ARTIFACT_ROOT\n' "$0" >&2
    exit 2
fi
app=$(realpath -e -- "$1"); host=$(realpath -e -- "$2"); gx=$(realpath -e -- "$3/QtQuick/Controls/Gxde")
lib=$(realpath -e -- "$4"); soname=$(basename -- "$4"); tests=$(realpath -e -- "$(dirname -- "$0")/..")
[[ -x $app && -x $host/node_modules/node/bin/node && -f $host/scripts/start-host.mjs ]]
mkdir -p -- "$5"; receipt=$(mktemp -d -- "$(realpath -e -- "$5")/panel-options-XXXXXXXX")
printf 'Private option receipt: %s\n' "$receipt"
seat=(bwrap --die-with-parent --new-session --unshare-all --cap-drop ALL --clearenv)
for path in /usr /bin /sbin /lib /lib64; do
    if [[ -L $path ]]; then seat+=(--symlink "$(readlink -- "$path")" "$path"); elif [[ -d $path ]]; then seat+=(--ro-bind "$path" "$path"); fi
done
seat+=(--dir /etc)
for path in /etc/ld.so.cache /etc/fonts /etc/X11 /etc/dbus-1 /etc/passwd /etc/group /etc/localtime; do
    if [[ -e $path ]]; then seat+=(--ro-bind "$(realpath -e -- "$path")" "$path"); fi
done
seat+=(--proc /proc --dev /dev --tmpfs /dev/shm --tmpfs /tmp --tmpfs /run --tmpfs /work --chmod 0700 /work --tmpfs /mnt
       --ro-bind "$app" /app/desktop --ro-bind "$gx" /gx/qml/QtQuick/Controls/Gxde --ro-bind "$lib" "/gx/lib/$soname"
       --ro-bind "$tests/panel_options" /tests/panel_options --bind "$receipt" /receipts)
for file in panel_reading/window.py attachments/desktop.py balance_x11.py balance_observation.py balance_refresh.py; do
    seat+=(--ro-bind "$tests/$file" "/tests/$file")
done
for member in scripts packages node_modules package.json gxde-host-runtime.json bin/gxde-computer-use; do
    if [[ -e $host/$member ]]; then seat+=(--ro-bind "$host/$member" "/runtime/$member"); fi
done
for ns in net mnt pid; do seat+=(--setenv "GXDE_DISTRIBUTION_OUTER_${ns^^}" "$(readlink "/proc/self/ns/$ns")"); done
seat+=(--chdir /work --setenv PATH /usr/bin:/bin --setenv M9_LANE /mnt --setenv HOME /work/home --setenv M9_TEST_HOME /work/home
       --setenv USERPROFILE /work/home --setenv TMPDIR /tmp --setenv XDG_RUNTIME_DIR /work/run --setenv XDG_CONFIG_HOME /work/config
       --setenv XDG_DATA_HOME /work/data --setenv XDG_STATE_HOME /work/state --setenv XDG_CACHE_HOME /work/cache
       --setenv LANG C.UTF-8 --setenv LC_ALL C.UTF-8 --setenv QT_QPA_PLATFORM xcb --setenv QT_QUICK_BACKEND software
       --setenv QML_IMPORT_PATH /gx/qml --setenv LD_LIBRARY_PATH /gx/lib:/gx/qml/QtQuick/Controls/Gxde
       --setenv QT_LINUX_ACCESSIBILITY_ALWAYS_ON 1 --setenv QT_ACCESSIBILITY 1 --setenv GTK_USE_PORTAL 0
       --setenv DSH_TELEMETRY_DISABLED 1 --setenv OTEL_SDK_DISABLED true --setenv DBUS_SYSTEM_BUS_ADDRESS unix:path=/run/no-system-bus)
rc=0
timeout --signal=TERM --kill-after=8s 130s "${seat[@]}" -- /bin/sh -ec '
    umask 077; mkdir -m700 /work/home /work/run /work/data /work/config /work/state /work/cache /work/host
    mkdir -m1777 /tmp/.X11-unix
    exec dbus-run-session -- /usr/bin/python3 -B /tests/panel_options/window.py
' >"$receipt/result.json" 2>"$receipt/seat.log" || rc=$?
printf '%d\n' "$rc" >"$receipt/exit"
exit "$rc"

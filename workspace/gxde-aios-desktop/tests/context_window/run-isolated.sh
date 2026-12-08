#!/usr/bin/env bash
# One installed --chat, stock packaged Host, and a private Linux X11/DBus seat.
set -euo pipefail
umask 077
if [[ $# != 5 ]]; then
    printf 'Usage: bash %s INSTALLED_DESKTOP PACKAGED_HOST GX_QML_IMPORT_ROOT BERNESE_SONAME_PATH ARTIFACT_ROOT\n' "${0##*/}" >&2
    exit 2
fi
app=$(realpath -e -- "$1"); runtime=$(realpath -e -- "$2")
gx=$(realpath -e -- "$3/QtQuick/Controls/Gxde")
lib=$(realpath -e -- "$4"); soname=$(basename -- "$4")
tests=$(realpath -e -- "$(dirname -- "$0")/..")
[[ -x $app && -x $runtime/node_modules/node/bin/node && -f $runtime/scripts/start-host.mjs &&
   -f $runtime/gxde-host-runtime.json && -f $gx/qmldir && -f $lib ]]
mkdir -p -- "$5"
output=$(mktemp -d -- "$(realpath -e -- "$5")/context-window-XXXXXXXX")
printf 'Private context-window receipt: %s\n' "$output"
helpers=(balance_x11.py balance_observation.py balance_refresh.py panel_reading/window.py
         attachments/desktop.py attachments/verify.py model_request_x11.py context_capacity_x11.py)
inputs=("$app" "$runtime/gxde-host-runtime.json" "$runtime/scripts/start-host.mjs"
        "$gx/qmldir" "$lib" "$tests/context_window/host.mjs"
        "$tests/context_window/window.py" "$tests/context_window/run-isolated.sh")
for p in "$gx"/*.so*; do if [[ -f $p ]]; then inputs+=("$p"); fi; done
for p in "${helpers[@]}"; do inputs+=("$tests/$p"); done
sha256sum -- "${inputs[@]}" >"$output/inputs.sha256"
seat=(bwrap --die-with-parent --new-session --unshare-all --cap-drop ALL --clearenv)
for p in /usr /bin /sbin /lib /lib64; do
    if [[ -L $p ]]; then seat+=(--symlink "$(readlink -- "$p")" "$p"); elif [[ -d $p ]]; then seat+=(--ro-bind "$p" "$p"); fi
done
seat+=(--dir /etc)
for p in /etc/ld.so.cache /etc/fonts /etc/X11 /etc/dbus-1 /etc/passwd /etc/group /etc/localtime /etc/alternatives; do
    if [[ -e $p ]]; then seat+=(--ro-bind "$p" "$p"); fi
done
seat+=(--proc /proc --dev /dev --tmpfs /dev/shm --tmpfs /tmp --tmpfs /mnt --tmpfs /run --tmpfs /work --chmod 0700 /work
       --ro-bind "$app" /app/desktop --ro-bind "$runtime" /runtime --bind "$output" /receipts
       --ro-bind "$gx" /gx/qml/QtQuick/Controls/Gxde --ro-bind "$lib" "/gx/lib/$soname")
for p in "${helpers[@]}" context_window/host.mjs context_window/window.py; do
    seat+=(--ro-bind "$tests/$p" "/tests/$p")
done
for ns in net mnt pid; do seat+=(--setenv "GXDE_DISTRIBUTION_OUTER_${ns^^}" "$(readlink "/proc/self/ns/$ns")"); done
seat+=(--chdir /work --setenv PATH /runtime/node_modules/node/bin:/usr/bin:/bin:/usr/sbin:/sbin
       --setenv M9_LANE /mnt --setenv HOME /work/home --setenv USERPROFILE /work/home --setenv M9_TEST_HOME /work/home
       --setenv DSH_HOME /work/host/dsh --setenv DSH_AGENTS_HOME /work/host/agents --setenv TMPDIR /tmp
       --setenv XDG_RUNTIME_DIR /work/run --setenv XDG_CONFIG_HOME /work/config --setenv XDG_DATA_HOME /work/data
       --setenv XDG_STATE_HOME /work/state --setenv XDG_CACHE_HOME /work/cache
       --setenv LANG zh_CN.UTF-8 --setenv LC_ALL zh_CN.UTF-8
       --setenv QT_QPA_PLATFORM xcb --setenv QT_QUICK_BACKEND software --setenv QT_SCALE_FACTOR 1
       --setenv QML_IMPORT_PATH /gx/qml --setenv LD_LIBRARY_PATH /gx/lib:/gx/qml/QtQuick/Controls/Gxde
       --setenv QT_LINUX_ACCESSIBILITY_ALWAYS_ON 1 --setenv QT_ACCESSIBILITY 1 --setenv GTK_USE_PORTAL 0
       --setenv DBUS_SYSTEM_BUS_ADDRESS unix:path=/run/no-system-bus --setenv DSH_TELEMETRY_DISABLED 1
       --setenv OTEL_SDK_DISABLED true --setenv PYTHONDONTWRITEBYTECODE 1)
rc=0
timeout --signal=TERM --kill-after=6s 240s "${seat[@]}" -- /bin/sh -ec '
    umask 077
    mkdir -m700 /work/home /work/host /work/run /work/config /work/data /work/state /work/cache
    mkdir -m1777 /tmp/.X11-unix
    exec dbus-run-session -- /usr/bin/python3 -B /tests/context_window/window.py
' >"$output/launcher.stdout" 2>"$output/launcher.stderr" || rc=$?
printf '%d\n' "$rc" >"$output/exit"
printf 'Context-window exit: %d\n' "$rc"
exit "$rc"

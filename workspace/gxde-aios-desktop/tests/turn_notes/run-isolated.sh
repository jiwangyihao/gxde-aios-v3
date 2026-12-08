#!/usr/bin/env bash
# Run the installed --chat and its own packaged Host. Only the test drivers come from the source tree.
set -euo pipefail
umask 077
if [[ $# != 3 ]]; then
    printf 'Usage: bash %s INSTALLED_PREFIX GXTK7_SDK PRIVATE_ARTIFACT_DIR\n' "${0##*/}" >&2
    exit 2
fi
prefix=$(realpath -e -- "$1"); sdk=$(realpath -e -- "$2"); tests=$(realpath -e -- "$(dirname -- "$0")/..")
app=$prefix/bin/gxde-aios-desktop; host=$prefix/libexec/gxde-aios/host
[[ -x $app && -x $host/node_modules/node/bin/node && -f $host/scripts/start-host.mjs &&
   -f $host/gxde-host-runtime.json && -f $sdk/share/gxtk7/sdk-manifest.json ]]
mkdir -p -- "$3"; out=$(mktemp -d -- "$(realpath -e -- "$3")/turn-notes-XXXXXXXX")
printf 'Private native footer receipt: %s\n' "$out"
sha256sum -- "$app" "$host/gxde-host-runtime.json" "$host/node_modules/node/bin/node" "$host/scripts/start-host.mjs" \
    "$host/scripts/local-profile.mjs" "$host/packages/workspace/package.json" "$host/packages/workspace/dist/panel.js" \
    "$host/node_modules/dsh-go-bridge/lib/index.js" "$sdk/share/gxtk7/sdk-manifest.json" \
    "$tests/turn_notes/host.mjs" "$tests/turn_notes/window.py" "$tests/turn_notes/run-isolated.sh" >"$out/inputs.sha256"
seat=(bwrap --die-with-parent --new-session --unshare-all --cap-drop ALL --clearenv)
for path in /usr /bin /sbin /lib /lib64; do
    if [[ -L $path ]]; then seat+=(--symlink "$(readlink -- "$path")" "$path"); elif [[ -d $path ]]; then seat+=(--ro-bind "$path" "$path"); fi
done
seat+=(--dir /etc)
for path in /etc/ld.so.cache /etc/fonts /etc/X11 /etc/dbus-1 /etc/passwd /etc/group /etc/localtime /etc/alternatives; do
    if [[ -e $path ]]; then seat+=(--ro-bind "$path" "$path"); fi
done
seat+=(--proc /proc --dev /dev --tmpfs /dev/shm --tmpfs /tmp --tmpfs /mnt --tmpfs /run --tmpfs /work --chmod 0700 /work
       --ro-bind "$prefix" /installation --dir /app --symlink /installation/bin/gxde-aios-desktop /app/desktop
       --symlink /installation/libexec/gxde-aios/host /runtime --ro-bind "$sdk" /kit
       --ro-bind "$tests" /tests --bind "$out" /receipts)
for ns in net mnt pid; do seat+=(--setenv "GXDE_DISTRIBUTION_OUTER_${ns^^}" "$(readlink "/proc/self/ns/$ns")"); done
seat+=(--chdir /work --setenv PATH /runtime/node_modules/node/bin:/usr/bin:/bin:/usr/sbin:/sbin
    --setenv M9_LANE /mnt --setenv M9_TEST_HOME /work/home --setenv HOME /work/home --setenv USERPROFILE /work/home
    --setenv DSH_HOME /work/host/dsh --setenv DSH_AGENTS_HOME /work/host/agents --setenv TMPDIR /tmp
    --setenv XDG_RUNTIME_DIR /work/run --setenv XDG_CONFIG_HOME /work/config --setenv XDG_DATA_HOME /work/data
    --setenv XDG_STATE_HOME /work/state --setenv XDG_CACHE_HOME /work/cache --setenv LANG en_US.UTF-8 --setenv LC_ALL en_US.UTF-8
    --setenv QT_QPA_PLATFORM xcb --setenv QT_QUICK_BACKEND software --setenv QT_SCALE_FACTOR 1
    --setenv QML_IMPORT_PATH /kit/lib/qt6/qml --setenv LD_LIBRARY_PATH /kit/lib --setenv QT_LINUX_ACCESSIBILITY_ALWAYS_ON 1
    --setenv QT_ACCESSIBILITY 1 --setenv GTK_USE_PORTAL 0 --setenv DBUS_SYSTEM_BUS_ADDRESS unix:path=/run/no-system-bus
    --setenv DSH_TELEMETRY_DISABLED 1 --setenv OTEL_SDK_DISABLED true --setenv PYTHONDONTWRITEBYTECODE 1)
rc=0
timeout --signal=TERM --kill-after=5s 120s "${seat[@]}" -- /bin/sh -ec '
    umask 077; mkdir -m700 /work/home /work/host /work/run /work/config /work/data /work/cache /work/state
    mkdir -m1777 /tmp/.X11-unix; exec dbus-run-session -- /usr/bin/python3 -B /tests/turn_notes/window.py
' >"$out/launcher.stdout" 2>"$out/launcher.stderr" || rc=$?
printf '%d\n' "$rc" >"$out/exit"; printf 'Installed turn notes exit: %d\n' "$rc"; exit "$rc"

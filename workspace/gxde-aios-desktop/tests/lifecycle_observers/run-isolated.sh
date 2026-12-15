#!/usr/bin/env bash
# Exercise the installed Qt client and its packaged Host on one disposable X11 seat.
set -euo pipefail
umask 077
[[ $# == 5 ]] || { echo 'Usage: run-isolated.sh APP HOST QML_ROOT BERNESE OUTPUT' >&2; exit 2; }
app=$(realpath -e "$1"); host=$(realpath -e "$2"); qml=$(realpath -e "$3"); lib=$(realpath -e "$4")
tests=$(realpath -e "$(dirname "$0")/.."); plugins=$(realpath -e "$tests/../../gxde-aios-plugins")
[[ -x $app && -x $host/node_modules/node/bin/node && -f $host/gxde-host-runtime.json ]]
mkdir -p -- "$5"; out=$(mktemp -d "$(realpath -e "$5")/lifecycle-XXXXXXXX"); echo "$out"
sha256sum "$app" "$host/gxde-host-runtime.json" "$host/node_modules/@deepseek-ai/dsh-session/lib/index.js" >"$out/inputs.sha256"
printf 'qa:x:1000:1000::/work/home:/bin/sh\n' >"$out/passwd"; printf 'qa:x:1000:\n' >"$out/group"
root=${GXDE_TEST_SYSROOT:-}
seat=(bwrap --unshare-all --unshare-user --new-session --die-with-parent --clearenv --uid 1000 --gid 1000 --cap-drop ALL
    --ro-bind "$root/usr" /usr --ro-bind "$root/etc" /etc --symlink usr/bin /bin --symlink usr/sbin /sbin
    --symlink usr/lib /lib --symlink usr/lib64 /lib64 --proc /proc --dev /dev --tmpfs /dev/shm --tmpfs /tmp
    --tmpfs /run --tmpfs /var --perms 0700 --tmpfs /work --chdir /work
    --ro-bind "$out/passwd" /etc/passwd --ro-bind "$out/group" /etc/group
    --ro-bind "$app" /app/desktop --ro-bind "$host" /mnt/host --ro-bind "$tests" /tests
    --ro-bind "$qml" /gx/qml --ro-bind "$lib" "/gx/lib/$(basename "$4")"
    --ro-bind "$plugins/test/context-host.mjs" /mnt/plugins/test/context-host.mjs
    --ro-bind "$plugins/test/context-loopback.mjs" /mnt/plugins/test/context-loopback.mjs
    --ro-bind "$tests/lifecycle_observers/host.mjs" /mnt/plugins/test/host.mjs
    --symlink /mnt/host/node_modules /mnt/plugins/node_modules --symlink /mnt/host/scripts /mnt/plugins/scripts
    --bind "$out" /mnt/run --perms 0700 --tmpfs /mnt/run/profile)
for ns in net mnt pid; do seat+=(--setenv "OUTER_${ns^^}" "$(readlink /proc/self/ns/$ns)"); done
if [[ -n ${LOCPATH:-} ]]; then seat+=(--ro-bind "$LOCPATH" /locale --setenv LOCPATH /locale); fi
seat+=(--setenv PATH /mnt/host/node_modules/node/bin:/usr/bin:/bin:/usr/sbin:/sbin
    --setenv HOME /work/home --setenv USERPROFILE /work/home --setenv TMPDIR /tmp
    --setenv XDG_CONFIG_HOME /work/config --setenv XDG_DATA_HOME /work/data --setenv XDG_STATE_HOME /work/state
    --setenv XDG_CACHE_HOME /work/cache --setenv XDG_RUNTIME_DIR /work/runtime --setenv LANG zh_CN.UTF-8
    --setenv LC_ALL zh_CN.UTF-8 --setenv LANGUAGE zh_CN --setenv QT_QPA_PLATFORM xcb --setenv QT_QUICK_BACKEND software
    --setenv QT_LINUX_ACCESSIBILITY_ALWAYS_ON 1 --setenv QT_ACCESSIBILITY 1 --setenv QT_SCALE_FACTOR 1 --setenv QT_FONT_DPI 96
    --setenv LD_LIBRARY_PATH /gx/lib --setenv QML_IMPORT_PATH /gx/qml --setenv GTK_USE_PORTAL 0
    --setenv DSH_TELEMETRY_DISABLED 1 --setenv OTEL_SDK_DISABLED true --setenv GIT_CONFIG_NOSYSTEM 1
    --setenv DBUS_SYSTEM_BUS_ADDRESS unix:path=/run/no-system-bus)
timeout -k 4 105 "${seat[@]}" -- /usr/bin/setpriv --no-new-privs /bin/sh -ec '
    umask 077; mkdir -m 700 home config data state cache runtime
    exec dbus-run-session -- /usr/bin/python3 -IB /tests/lifecycle_observers/window.py'

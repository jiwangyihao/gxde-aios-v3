#!/usr/bin/env bash
# Exercise the installed Qt client and its packaged Host on one disposable X11 seat.
set -euo pipefail
umask 077
[[ $# == 6 ]] || { echo 'Usage: run-installed-x11.sh CASE APP HOST QML_ROOT BERNESE OUTPUT' >&2; exit 2; }
scenario=$1; shift
app=$(realpath -e "$1"); host=$(realpath -e "$2")
tests=$(realpath -e "$(dirname "$0")"); plugins=$(realpath -e "$tests/../../gxde-aios-plugins")
[[ -x $app && -x $host/node_modules/node/bin/node && -f $host/gxde-host-runtime.json ]] || {
    echo "Expected an installed desktop and packaged Host: $app, $host" >&2; exit 2;
}
limit=150
helper=
case "$scenario" in
    file_checkpoint)
        prefix=checkpoint; helper=file-tool-turns.mjs
        inputs=("$host/packages/workspace/dist/checkpoint-panel.js") ;;
    lifecycle_observers)
        prefix=lifecycle; helper=context-loopback.mjs; limit=105
        inputs=("$host/node_modules/@deepseek-ai/dsh-session/lib/index.js") ;;
    workspace_read)
        prefix=workspace-read
        inputs=("$host/node_modules/@deepseek-ai/dsh-api-workspace-files/lib/index.js"
                "$host/node_modules/@deepseek-ai/dsh-tool-fs/lib/index.js") ;;
    *) echo "Unknown installed Qt case: $scenario" >&2; exit 2 ;;
esac
mkdir -p -- "$5"; out=$(mktemp -d "$(realpath -e "$5")/$prefix-XXXXXXXX"); echo "$out"
sha256sum "$app" "$host/gxde-host-runtime.json" "${inputs[@]}" >"$out/inputs.sha256"
printf 'qa:x:1000:1000::/work/home:/bin/sh\n' >"$out/passwd"; printf 'qa:x:1000:\n' >"$out/group"
seat=(bash "$tests/x11-runtime.sh" --gxtk7-import "$3" "$4" --uid 1000 --gid 1000 --cap-drop ALL
    --tmpfs /var --perms 0700 --tmpfs /work --chdir /work
    --ro-bind "$out/passwd" /etc/passwd --ro-bind "$out/group" /etc/group
    --ro-bind "$app" /app/desktop --ro-bind "$host" /mnt/host --ro-bind "$tests" /tests
    --ro-bind "$plugins/test/context-host.mjs" /mnt/plugins/test/context-host.mjs
    --ro-bind "$tests/$scenario/host.mjs" /mnt/plugins/test/host.mjs
    --symlink /mnt/host/node_modules /mnt/plugins/node_modules --symlink /mnt/host/scripts /mnt/plugins/scripts
    --bind "$out" /mnt/run --perms 0700 --tmpfs /mnt/run/profile)
if [[ -n $helper ]]; then seat+=(--ro-bind "$plugins/test/$helper" "/mnt/plugins/test/$helper"); fi
for ns in net mnt pid; do seat+=(--setenv "OUTER_${ns^^}" "$(readlink /proc/self/ns/$ns)"); done
if [[ -n ${LOCPATH:-} ]]; then seat+=(--ro-bind "$LOCPATH" /locale --setenv LOCPATH /locale); fi
seat+=(--setenv PATH /mnt/host/node_modules/node/bin:/usr/bin:/bin:/usr/sbin:/sbin
    --setenv HOME /work/home --setenv USERPROFILE /work/home --setenv TMPDIR /tmp
    --setenv XDG_CONFIG_HOME /work/config --setenv XDG_DATA_HOME /work/data --setenv XDG_STATE_HOME /work/state
    --setenv XDG_CACHE_HOME /work/cache --setenv XDG_RUNTIME_DIR /work/runtime --setenv LANG zh_CN.UTF-8
    --setenv LC_ALL zh_CN.UTF-8 --setenv LANGUAGE zh_CN --setenv QT_QPA_PLATFORM xcb --setenv QT_QUICK_BACKEND software
    --setenv QT_LINUX_ACCESSIBILITY_ALWAYS_ON 1 --setenv QT_ACCESSIBILITY 1 --setenv QT_SCALE_FACTOR 1 --setenv QT_FONT_DPI 96
    --setenv GTK_USE_PORTAL 0
    --setenv DSH_TELEMETRY_DISABLED 1 --setenv OTEL_SDK_DISABLED true --setenv GIT_CONFIG_NOSYSTEM 1
    --setenv DBUS_SYSTEM_BUS_ADDRESS unix:path=/run/no-system-bus)
exec timeout -k 4 "$limit" "${seat[@]}" -- /usr/bin/setpriv --no-new-privs /bin/sh -ec '
    umask 077; mkdir -m 700 home config data state cache runtime /tmp/.X11-unix
    test -x /usr/libexec/at-spi2-registryd || { echo "Missing /usr/libexec/at-spi2-registryd in X11 runtime" >&2; exit 2; }
    if [ "$1" = /tests/file_checkpoint/window.py ] && [ ! -x /usr/bin/git ]; then
        echo "Missing /usr/bin/git in X11 runtime" >&2; exit 2
    fi
    ld.so --list /app/desktop >/dev/null
    ld.so --list /gx/qml/QtQuick/Controls/Gxde/libgxde_style_pluginplugin.so >/dev/null
    exec dbus-run-session -- /usr/bin/python3 -IB "$1"' sh "/tests/$scenario/window.py"

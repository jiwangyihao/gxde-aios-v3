#!/usr/bin/env bash
# Official Todo authority: two untouched --todo Qt seats, unavailable host, reconnect, cold clients and host.
set -euo pipefail
umask 077
here=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
inside=false
if [[ ${1:-} == --inside ]]; then inside=true; shift; fi
[[ $# == 0 || ( $# == 1 && $1 == --ack-loss ) ]]
if $inside; then
    [[ $M9_LANE == /mnt && $HOME == "$M9_TEST_HOME" && $DSH_HOME == /mnt/profile/dsh ]]
    for ns in net mnt pid; do
        key="F050_OUTER_${ns^^}"
        [[ $(readlink "/proc/self/ns/$ns") != "${!key}" ]]
    done
    mkdir -m 700 -p "$HOME" "$DSH_HOME" "$DSH_AGENTS_HOME" "$F050_STATE" "$XDG_CONFIG_HOME" \
        "$XDG_DATA_HOME" "$XDG_CACHE_HOME" "$XDG_STATE_HOME" "$XDG_RUNTIME_DIR"
    mkdir -m 700 -p "$F050_STATE/locale"
    localedef --no-archive -i zh_CN -f UTF-8 "$F050_STATE/locale/zh_CN.UTF-8"
    if [[ ${1:-} == --ack-loss ]]; then exec /usr/bin/python3 -B "$here/ack_loss.py"; fi
    exec /usr/bin/python3 -B "$here/desktop.py"
fi
lane=$(realpath -e "${M9_LANE:?}")
build=$(realpath -e "${F050_BUILD_ROOT:?}")
evidence=$(realpath -e "${M9_EVIDENCE:?}")
source_root=$(cd "$here/../../.." && pwd -P)
[[ $M9_TEST_HOME == "$lane/profile/home" && $build == "$lane/build/"* && $evidence == "$lane/evidence/"* ]]
app="$build/desktop/gxde-aios-desktop"
plugin="$build/plugins/packages/todo/dist/index.js"
[[ -x $app && -f $plugin && -x $lane/deps/node_modules/node/bin/node ]]
[[ -f $build/plugins/packages/todo/package.json && -f $build/plugins/packages/todo/cordis.patch.yml ]]
for tool in bwrap strace xvfb-run dbus-run-session Xvfb openbox xauth xdotool xprop; do command -v "$tool" >/dev/null; done
run=$(mktemp -d "$evidence/run-$(date -u +%Y%m%dT%H%M%SZ)-XXXXXXXX")
name=${run##*/}
printf '%s\n' "$run"
set +e
# Process lifecycle only: do not trace arguments, HTTP payloads, login URLs, or the environment.
strace -f -qq -e trace=clone,clone3,fork,vfork,wait4,waitid,exit,exit_group -e signal=none -o "$run/process-exits.strace" \
    bwrap --die-with-parent --new-session --unshare-all --clearenv \
    --ro-bind /usr /usr --symlink usr/bin /bin --symlink usr/sbin /sbin --symlink usr/lib /lib --symlink usr/lib64 /lib64 \
    --ro-bind /etc /etc --proc /proc --dev /dev --tmpfs /dev/shm --tmpfs /tmp --tmpfs /run --tmpfs /mnt \
    --dir /mnt/profile --dir /mnt/tmp --dir /mnt/evidence --ro-bind "$lane/deps" /mnt/deps --ro-bind "$lane/deps" "$lane/deps" \
    --ro-bind "$source_root" "$source_root" --ro-bind "$build" "$build" --bind "$run" "/mnt/evidence/$name" --chdir "$here" \
    --setenv PATH /mnt/deps/node_modules/node/bin:/usr/bin:/bin --setenv LANG C.UTF-8 --setenv LC_ALL C.UTF-8 \
    --setenv M9_LANE /mnt --setenv M9_TEST_HOME /mnt/profile/home --setenv M9_EVIDENCE /mnt/evidence \
    --setenv HOME /mnt/profile/home --setenv USERPROFILE /mnt/profile/home --setenv DSH_HOME /mnt/profile/dsh \
    --setenv DSH_AGENTS_HOME /mnt/profile/agents --setenv TMPDIR /mnt/tmp --setenv XDG_RUNTIME_DIR /mnt/profile/run \
    --setenv XDG_CONFIG_HOME /mnt/profile/config --setenv XDG_DATA_HOME /mnt/profile/data --setenv XDG_CACHE_HOME /mnt/profile/cache \
    --setenv XDG_STATE_HOME /mnt/profile/state --setenv F050_STATE /mnt/profile/f050 --setenv F050_RUN "/mnt/evidence/$name" \
    --setenv F050_SOURCE_ROOT "$source_root" --setenv F050_BUILD_ROOT "$build" --setenv F050_DESKTOP "$app" \
    --setenv F050_PLUGIN "$plugin" --setenv F050_MODULES /mnt/deps/node_modules \
    --setenv F050_OUTER_NET "$(readlink /proc/self/ns/net)" --setenv F050_OUTER_MNT "$(readlink /proc/self/ns/mnt)" \
    --setenv F050_OUTER_PID "$(readlink /proc/self/ns/pid)" --setenv QT_QPA_PLATFORM xcb --setenv QT_SCALE_FACTOR 1 \
    --setenv QT_QUICK_BACKEND software --setenv QT_QUICK_CONTROLS_STYLE Fusion --setenv QT_ACCESSIBILITY 1 \
    --setenv QT_LINUX_ACCESSIBILITY_ALWAYS_ON 1 --setenv GTK_USE_PORTAL 0 --setenv NO_PROXY 127.0.0.1,localhost \
    --setenv DBUS_SYSTEM_BUS_ADDRESS unix:path=/run/no-todo-authority-system-bus --setenv DSH_TELEMETRY_DISABLED 1 \
    --setenv OTEL_SDK_DISABLED true --setenv PYTHONDONTWRITEBYTECODE 1 -- /bin/bash "$here/run-isolated.sh" --inside "$@" \
    >"$run/launcher.stdout" 2>"$run/launcher.stderr"
code=$?
printf '%d\n' "$code" >"$run/launcher.exit"
printf 'Todo-authority: exit=%d evidence=%s\n' "$code" "$run"
exit "$code"

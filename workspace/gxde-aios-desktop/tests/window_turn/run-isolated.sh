#!/usr/bin/env bash
# One case per namespace and profile. Preserve the original observer, Qt and wrapper exits.
set -euo pipefail
umask 077
here=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
if [[ ${1:-} == --inside ]]; then
    [[ $# == 1 && $M9_LANE == /mnt && $HOME == "$M9_TEST_HOME" && $DSH_HOME == /mnt/profile/dsh ]]
    for ns in net mnt pid; do k=F014_OUTER_${ns^^}; [[ $(readlink /proc/self/ns/"$ns") != "${!k}" ]]; done
    mkdir -p -m 700 "$HOME" "$DSH_HOME" "$DSH_AGENTS_HOME" "$XDG_CONFIG_HOME" "$XDG_DATA_HOME" \
        "$XDG_STATE_HOME" "$XDG_CACHE_HOME" "$XDG_RUNTIME_DIR" "$F014_STATE" "$TMPDIR"
    tracer=()
    if [[ ${F014_DRIVER:-desktop.py} == compact.py ]]; then
        # Trace inside the private PID namespace so signal targets match the native witnesses.
        tracer=(strace -f -qq -ttt -yy
            -e trace=clone,clone3,fork,vfork,wait4,waitid,exit,exit_group,kill,tkill,tgkill,rt_sigqueueinfo,rt_tgsigqueueinfo,pidfd_send_signal
            -e signal=all -o "$F014_RUN/process-exits.strace")
    fi
    exec "${tracer[@]}" xvfb-run -a -e "$F014_RUN/xvfb.stderr" -s '-screen 0 1600x1000x24 -dpi 96 -nolisten tcp -noreset' \
        dbus-run-session -- /usr/bin/python3 -B "$here/${F014_DRIVER:-desktop.py}"
fi
[[ $# == 1 ]]
case $1 in
    resident|exit|owned) host_case=$1; driver=desktop.py ;;
    compact-external) host_case=exit; driver=compact.py ;;
    compact-owned) host_case=owned; driver=compact.py ;;
    session-scope) host_case=exit; driver=session_scope.py ;;
    *) exit 2 ;;
esac
lane=$(realpath -e "${M9_LANE:?}")
build=$(realpath -e "${F014_BUILD_ROOT:?}")
evidence=$(realpath -e "${M9_EVIDENCE:?}")
source_root=$(cd "$here/../../.." && pwd -P)
[[ $M9_TEST_HOME == "$lane/profile/home" && ( $build == "$lane/build" || $build == "$lane/build/"* ) && $evidence == "$lane/evidence/"* ]]
elf="$build/desktop/gxde-aios-desktop"; runtime=$(realpath -e "${F014_RUNTIME_ROOT:-$build/runtime}")
[[ -x $elf && -x $runtime/node_modules/node/bin/node && -f $runtime/node_modules/@deepseek-ai/dsh/lib/bin.js ]]
for x in bwrap strace xvfb-run Xvfb xauth openbox xdotool xwininfo xprop dbus-run-session; do command -v "$x" >/dev/null; done
output=$(mktemp -d "$evidence/$1-$(date -u +%Y%m%dT%H%M%SZ)-XXXXXXXX")
name=${output##*/}
printf '%s\n' "$output"
set +e
# No execve/argv, environment, stream data or HTTP bodies in the process trace.
tracer=(strace -f -qq -e trace=clone,clone3,fork,vfork,wait4,waitid,exit,exit_group -e signal=none -o "$output/process-exits.strace")
if [[ $driver == compact.py ]]; then tracer=(); fi
"${tracer[@]}" bwrap --die-with-parent --new-session --unshare-all --clearenv \
    --ro-bind /usr /usr --symlink usr/bin /bin --symlink usr/sbin /sbin --symlink usr/lib /lib --symlink usr/lib64 /lib64 \
    --ro-bind /etc /etc --proc /proc --dev /dev --tmpfs /dev/shm --tmpfs /tmp --tmpfs /run --tmpfs /mnt \
    --dir /mnt/profile --dir /mnt/tmp --dir /mnt/evidence --ro-bind "$runtime" /mnt/deps \
    --ro-bind "$source_root" "$source_root" --ro-bind "$build/desktop" "$build/desktop" \
    --bind "$output" "/mnt/evidence/$name" --chdir "$here" \
    --setenv PATH /mnt/deps/node_modules/node/bin:/usr/bin:/bin --setenv LANG C.UTF-8 --setenv LC_ALL C.UTF-8 \
    --setenv HOME /mnt/profile/home --setenv M9_TEST_HOME /mnt/profile/home --setenv USERPROFILE /mnt/profile/home \
    --setenv M9_LANE /mnt --setenv M9_EVIDENCE /mnt/evidence --setenv DSH_HOME /mnt/profile/dsh --setenv DSH_AGENTS_HOME /mnt/profile/agents \
    --setenv TMPDIR /mnt/tmp --setenv XDG_RUNTIME_DIR /mnt/profile/run --setenv XDG_CONFIG_HOME /mnt/profile/config \
    --setenv XDG_CACHE_HOME /mnt/profile/cache --setenv XDG_STATE_HOME /mnt/profile/state --setenv XDG_DATA_HOME /mnt/profile/data \
    --setenv F014_CASE "$host_case" --setenv F014_DRIVER "$driver" --setenv F014_STATE /mnt/profile/f014 --setenv F014_RUN "/mnt/evidence/$name" \
    --setenv F014_SOURCE_ROOT "$source_root" --setenv F014_BUILD_ROOT "$build" --setenv F014_DESKTOP "$elf" \
    --setenv F014_MODULES /mnt/deps/node_modules --setenv GXDE_DSH_NODE /mnt/deps/node_modules/node/bin/node \
    --setenv GXDE_DSH_CLI /mnt/deps/node_modules/@deepseek-ai/dsh/lib/bin.js \
    --setenv F014_OUTER_NET "$(readlink /proc/self/ns/net)" --setenv F014_OUTER_MNT "$(readlink /proc/self/ns/mnt)" \
    --setenv F014_OUTER_PID "$(readlink /proc/self/ns/pid)" --setenv QT_QPA_PLATFORM xcb --setenv QT_SCALE_FACTOR 1 \
    --setenv QT_QUICK_BACKEND software --setenv QT_QUICK_CONTROLS_STYLE Fusion --setenv QT_ACCESSIBILITY 1 \
    --setenv QT_LINUX_ACCESSIBILITY_ALWAYS_ON 1 --setenv GTK_USE_PORTAL 0 --setenv NO_PROXY localhost,127.0.0.1 \
    --setenv DBUS_SYSTEM_BUS_ADDRESS unix:path=/run/no-f014-system-bus --setenv DSH_TELEMETRY_DISABLED 1 \
    --setenv OTEL_SDK_DISABLED true --setenv PYTHONDONTWRITEBYTECODE 1 -- /bin/bash "$here/run-isolated.sh" --inside \
    >"$output/launcher.stdout" 2>"$output/launcher.stderr"
code=$?
printf '%d\n' "$code" >"$output/launcher.exit"
printf 'F014 %s: exit=%d evidence=%s\n' "$1" "$code" "$output"
exit "$code"

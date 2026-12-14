#!/bin/sh
# Replay both installed consumers, never the operator's terminal or profile.
set -eu
umask 077
case "$#:${3-}" in
    2:) kinds='pty headless' ;;
    3:--resume-only) kinds=headless ;;
    3:--arguments-only) kinds=arguments ;;
    3:--inflight-only) kinds=inflight ;;
    *) echo 'Usage: f113-installed.sh INSTALL_PREFIX NEW_RESULT_DIRECTORY [--resume-only|--arguments-only|--inflight-only]' >&2; exit 2 ;;
esac
prefix=$(realpath -e -- "$1")
test -x "$prefix/bin/gxde-aios-cli"
cases=$(dirname -- "$(realpath -e -- "$0")")
output=$(realpath -m -- "$2")
mkdir -- "$output"
mkdir -- "$output/etc"
printf '%s\n' '127.0.0.1 localhost' '::1 localhost' > "$output/etc/hosts"
tr -d '-' < /proc/sys/kernel/random/uuid > "$output/etc/machine-id"
shift 2
if [ "$kinds" = inflight ]; then
    set -- --size 1048576 --tmpfs /fault --ro-bind "$cases/f113-pty.py" /f113-pty.py \
        --ro-bind "$cases/f113-headless.py" /f113-headless.py -- /usr/bin/python3 -I -B /probe.py
elif [ "$kinds" = arguments ]; then
    set -- --ro-bind "$cases/f113-pty.py" /f113-pty.py --ro-bind "$cases/f113-headless.py" /f113-headless.py \
        --ro-bind "$cases/f113-activity.mjs" /f113-activity.mjs -- /usr/bin/python3 -I -B /probe.py
else
    set -- -- /usr/bin/python3 -I -B /probe.py --cli /opt/aios/bin/gxde-aios-cli --output /private/result "$@"
fi
for kind in $kinds; do
    root="$output/$kind"
    mkdir -- "$root" "$root/work" "$root/run" "$root/config" "$root/data" "$root/cache" "$root/tmp" "$root/state"
    /usr/bin/bwrap --unshare-all --new-session --die-with-parent --cap-drop ALL --clearenv \
        --ro-bind /usr /usr --symlink usr/bin /bin --ro-bind-try /lib /lib --ro-bind-try /lib64 /lib64 \
        --ro-bind "$output/etc" /etc --dev /dev --proc /proc --tmpfs /run --tmpfs /tmp \
        --ro-bind "$prefix" /opt/aios --ro-bind "$cases/f113-$kind.py" /probe.py --bind "$root" /private \
        --chdir /private/work --setenv PATH /usr/bin:/bin --setenv TERM xterm-256color --setenv LC_ALL C.UTF-8 \
        --setenv LANG C.UTF-8 --setenv HOME /private --setenv TMPDIR /private/tmp --setenv DSH_HOME /private/dsh \
        --setenv DSH_AGENTS_HOME /private/agents --setenv XDG_RUNTIME_DIR /private/run --setenv XDG_CONFIG_HOME /private/config \
        --setenv XDG_CACHE_HOME /private/cache --setenv XDG_STATE_HOME /private/state --setenv XDG_DATA_HOME /private/data \
        --setenv DSH_TELEMETRY_DISABLED 1 --setenv OTEL_SDK_DISABLED true --setenv NO_UPDATE_NOTIFIER 1 \
        --setenv CHOKIDAR_USEPOLLING true "$@" </dev/null
done

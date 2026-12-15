#!/bin/sh
# Usage: sh run-isolated.sh ACPX_NODE_MODULES DSH_NODE_MODULES EMPTY_PRIVATE_OUTPUT
set -eu
umask 077
fail() { printf '%s\n' "$1" >&2; exit 2; }
[ "$#" -eq 3 ] || fail 'expected acpx dependencies, dsh dependencies and an empty private output directory'
client=$(realpath -e -- "$1"); host=$(realpath -e -- "$2"); out=$(realpath -e -- "$3")
suite=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd -P)
[ "$(basename -- "$client")" = node_modules ] && [ -f "$client/acpx/dist/runtime.js" ] &&
    [ "$(basename -- "$host")" = node_modules ] && [ -x "$host/node/bin/node" ] && [ -f "$host/@deepseek-ai/dsh/lib/bin.js" ] || fail 'pinned client and stock DSH dependencies are required'
[ -d "$out" ] && [ "$(stat -c '%u:%a' -- "$out")" = "$(id -u):700" ] &&
    [ -z "$(find "$out" -mindepth 1 -maxdepth 1 -printf x -quit)" ] || fail 'evidence must be an owned empty directory (0700)'
for input in "$client" "$host" "$suite"; do
    case "$out/" in "$input/"*) fail 'evidence overlaps a read-only input';; esac
    case "$input/" in "$out/"*) fail 'evidence contains a read-only input';; esac
done
rc=0
bwrap --die-with-parent --new-session --unshare-all --clearenv --cap-drop ALL \
    --ro-bind /usr /usr --symlink usr/bin /bin --symlink usr/sbin /sbin \
    --symlink usr/lib /lib --symlink usr/lib64 /lib64 --dir /etc --proc /proc --dev /dev \
    --tmpfs /run --tmpfs /tmp --tmpfs /case --dir /app --dir /dsh \
    --ro-bind "$client" /app/node_modules --ro-bind "$host" /dsh/node_modules \
    --ro-bind "$suite/../../../gxde-aios-plugins/scripts/acp-session.mjs" /app/acp-session.mjs \
    --ro-bind "$suite/caller.mjs" /app/caller.mjs --ro-bind "$suite/approval-audit.mjs" /app/approval-audit.mjs \
    --bind "$out" /evidence --chdir /app \
    --setenv PATH /dsh/node_modules/node/bin:/usr/bin:/bin --setenv LANG C.UTF-8 --setenv LC_ALL C.UTF-8 \
    --setenv HOME /case/profile --setenv USERPROFILE /case/profile --setenv DSH_HOME /case/profile/dsh \
    --setenv DSH_AGENTS_HOME /case/profile/agents --setenv XDG_CONFIG_HOME /case/config \
    --setenv XDG_DATA_HOME /case/data --setenv XDG_CACHE_HOME /case/cache --setenv XDG_STATE_HOME /case/state \
    --setenv XDG_RUNTIME_DIR /case/run --setenv TMPDIR /tmp --setenv CI true --setenv NO_COLOR 1 \
    --setenv DSH_PERMISSION_MODE read-only --setenv DSH_TELEMETRY_DISABLED 1 --setenv OTEL_SDK_DISABLED true \
    --setenv F114_PARENT_NET "$(readlink /proc/self/ns/net)" --setenv F114_PARENT_PID "$(readlink /proc/self/ns/pid)" \
    --setenv F114_PARENT_MNT "$(readlink /proc/self/ns/mnt)" \
    -- /bin/sh -ec 'umask 077; mkdir -p "$HOME" "$DSH_HOME" "$DSH_AGENTS_HOME" "$XDG_CONFIG_HOME" "$XDG_DATA_HOME" "$XDG_CACHE_HOME" "$XDG_STATE_HOME" "$XDG_RUNTIME_DIR"; exec timeout -k 4s 110s dbus-run-session -- node /app/caller.mjs' \
    >"$out/caller.stdout" 2>"$out/caller.stderr" || rc=$?
printf '%s\n' "$rc" >"$out/run.exit"
exit "$rc"

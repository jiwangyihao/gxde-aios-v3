#!/bin/sh
# Run the external application with a pinned Node/DSH/SDK dependency installation.
# Usage: sh run-external.sh NODE_MODULES EMPTY_PRIVATE_EVIDENCE_DIRECTORY
set -eu
umask 077
fail() { printf '%s\n' "$1" >&2; exit 2; }
[ "$#" -eq 2 ] || fail 'expected node_modules and a fresh private evidence directory'
modules=$(realpath -e -- "$1"); out=$(realpath -e -- "$2")
suite=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd -P)
[ "$(basename -- "$modules")" = node_modules ] && [ -x "$modules/node/bin/node" ] &&
    [ -f "$modules/@deepseek-ai/dsh-sdk-client/lib/index.js" ] || fail 'a complete, pinned SDK installation is required'
[ -d "$out" ] && [ "$(stat -c '%u:%a' "$out")" = "$(id -u):700" ] &&
    [ -z "$(find "$out" -mindepth 1 -maxdepth 1 -printf x -quit)" ] || fail 'evidence must be an empty, owned directory (0700)'
for root in "$modules" "$suite"; do
    case "$out/" in "$root/"*) fail 'evidence overlaps inputs';; esac
    case "$root/" in "$out/"*) fail 'evidence contains inputs';; esac
done
rc=0
bwrap --die-with-parent --new-session --unshare-all --clearenv --cap-drop ALL \
    --ro-bind /usr /usr --symlink usr/bin /bin --symlink usr/sbin /sbin \
    --symlink usr/lib /lib --symlink usr/lib64 /lib64 --dir /etc --proc /proc --dev /dev \
    --tmpfs /tmp --tmpfs /run --tmpfs /case --dir /app --dir /deps \
    --ro-bind "$modules" /deps/node_modules --symlink /deps/node_modules /app/node_modules \
    --ro-bind "$suite/external.mjs" /app/external.mjs --bind "$out" /evidence \
    --setenv PATH /deps/node_modules/node/bin:/usr/bin:/bin --setenv LANG C.UTF-8 --setenv LC_ALL C.UTF-8 \
    --setenv HOME /case/profile --setenv USERPROFILE /case/profile --setenv DSH_HOME /case/profile/dsh \
    --setenv DSH_AGENTS_HOME /case/profile/agents --setenv XDG_RUNTIME_DIR /case/run --setenv TMPDIR /tmp \
    --setenv XDG_CONFIG_HOME /case/config --setenv XDG_DATA_HOME /case/data --setenv XDG_STATE_HOME /case/state \
    --setenv XDG_CACHE_HOME /case/cache --setenv CI true --setenv NO_COLOR 1 \
    --setenv DSH_PERMISSION_MODE read-only --setenv DSH_TELEMETRY_DISABLED 1 --setenv OTEL_SDK_DISABLED true \
    --setenv F119_PARENT_NET "$(readlink /proc/self/ns/net)" --setenv F119_PARENT_PID "$(readlink /proc/self/ns/pid)" \
    --setenv F119_PARENT_MNT "$(readlink /proc/self/ns/mnt)" --chdir /app \
    -- /bin/sh -ec 'umask 077; mkdir -p "$HOME" "$DSH_HOME" "$DSH_AGENTS_HOME" "$XDG_RUNTIME_DIR" "$XDG_CONFIG_HOME" "$XDG_DATA_HOME" "$XDG_STATE_HOME" "$XDG_CACHE_HOME" /case/project; exec timeout -k 5s 90s dbus-run-session -- node /app/external.mjs' \
    >"$out/consumer.stdout" 2>"$out/consumer.stderr" || rc=$?
printf '%s\n' "$rc" >"$out/run.exit"
exit "$rc"

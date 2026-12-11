#!/bin/sh
# Usage: sh run-isolated.sh INSTALLED_GXDE_HOST EMPTY_PRIVATE_EVIDENCE_DIRECTORY
set -eu
umask 077
fail() { printf '%s\n' "$1" >&2; exit 2; }
[ "$#" -eq 2 ] || fail 'expected a complete installed Host and empty private evidence directory'
host=$(realpath -e -- "$1"); out=$(realpath -e -- "$2")
suite=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd -P)
vector=$(realpath -e "$suite/../../attachments")
[ -f "$host/gxde-host-runtime.json" ] && [ -f "$host/scripts/start-host.mjs" ] &&
  [ -x "$host/node_modules/node/bin/node" ] && [ -f "$host/node_modules/@dsh-go/plugin-kit/package.json" ] ||
  fail 'installed Host with Node and the native plugin kit required'
[ -d "$out" ] && [ "$(stat -c '%u:%a' "$out")" = "$(id -u):700" ] &&
  [ -z "$(find "$out" -mindepth 1 -maxdepth 1 -printf x -quit)" ] || fail 'evidence must be an owned empty directory (0700)'
for input in "$host" "$suite" "$vector"; do
  case "$out/" in "$input/"*) fail 'evidence overlaps an input';; esac
  case "$input/" in "$out/"*) fail 'evidence contains an input';; esac
done
rc=0
bwrap --die-with-parent --new-session --unshare-all --clearenv --cap-drop ALL \
    --ro-bind /usr /usr --symlink usr/bin /bin --symlink usr/sbin /sbin --symlink usr/lib /lib --symlink usr/lib64 /lib64 \
    --dir /etc --proc /proc --dev /dev --tmpfs /tmp --tmpfs /run --tmpfs /case --dir /app \
    --ro-bind "$host" /host --symlink /host/node_modules /app/node_modules \
    --ro-bind "$suite/witness.mjs" /app/witness.mjs --ro-bind "$suite/package" /app/package \
    --ro-bind "$vector" /app/vector --bind "$out" /evidence --chdir /case \
    --setenv PATH /host/node_modules/node/bin:/usr/bin:/bin --setenv LANG C.UTF-8 --setenv LC_ALL C.UTF-8 \
    --setenv HOME /case/home --setenv USERPROFILE /case/home --setenv DSH_HOME /case/dsh --setenv DSH_AGENTS_HOME /case/agents \
    --setenv XDG_CONFIG_HOME /case/config --setenv XDG_DATA_HOME /case/data --setenv XDG_CACHE_HOME /case/cache \
    --setenv XDG_STATE_HOME /case/state --setenv XDG_RUNTIME_DIR /case/run --setenv TMPDIR /tmp \
    --setenv DSH_PERMISSION_MODE read-only --setenv DSH_TELEMETRY_DISABLED 1 --setenv OTEL_SDK_DISABLED true \
    --setenv F122_PARENT_NET "$(readlink /proc/self/ns/net)" --setenv F122_PARENT_PID "$(readlink /proc/self/ns/pid)" \
    --setenv F122_PARENT_MNT "$(readlink /proc/self/ns/mnt)" \
    -- /bin/sh -ec 'umask 077; mkdir -p "$HOME" "$DSH_HOME" "$DSH_AGENTS_HOME" "$XDG_CONFIG_HOME" "$XDG_DATA_HOME" "$XDG_CACHE_HOME" "$XDG_STATE_HOME" "$XDG_RUNTIME_DIR" /case/work; exec timeout -k 3s 35s dbus-run-session -- node /app/witness.mjs' \
    >"$out/consumer.stdout" 2>"$out/consumer.stderr" || rc=$?
printf '%s\n' "$rc" >"$out/run.exit"
exit "$rc"

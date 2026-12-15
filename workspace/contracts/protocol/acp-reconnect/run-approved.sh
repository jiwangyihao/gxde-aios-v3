#!/bin/sh
# Fresh private volume per case; hot and cold are different acpx callers and different installed DSH processes.
# Usage: sh run-approved.sh ACPX_NODE_MODULES DSH_NODE_MODULES EMPTY_PRIVATE_OUTPUT known|unknown
set -eu
umask 077
fail() { printf '%s\n' "$1" >&2; exit 2; }
[ "$#" = 4 ] || fail 'expected acpx dependencies, installed DSH dependencies, empty output and known|unknown'
case "$4" in known|unknown) ;; *) fail 'unknown cut point' ;; esac
client=$(realpath -e -- "$1"); host=$(realpath -e -- "$2"); out=$(realpath -e -- "$3")
suite=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd -P)
[ "$(basename "$client")" = node_modules ] && [ "$(basename "$host")" = node_modules ] || fail 'expected two installed dependency roots'
[ -d "$out" ] && [ "$(stat -c '%u:%a' "$out")" = "$(id -u):700" ] && [ -z "$(find "$out" -mindepth 1 -maxdepth 1 -printf x -quit)" ] || fail 'new owned private output required'
for input in "$client" "$host" "$suite"; do
    case "$out/" in "$input/"*) fail 'overlapping output' ;; esac
    case "$input/" in "$out/"*) fail 'overlapping input' ;; esac
done
pin() { [ "$(sha256sum "$1" | cut -d' ' -f1)" = "$2" ] || fail 'wrong installed input'; }
pin "$client/acpx/dist/runtime.js" 70863f89809edb6a705120a8bd3f306290f9a5a686ac9fb25308249170262bf7
pin "$host/../gxde-host-runtime.json" f14ee0faf374b5a10ca695fa38fdf32a653847a8525657af18d293779d918456
pin "$host/node/bin/node" 16143bdaa79716e871d3d9b2f50ce680bca293eba7f0c3fc1d004ed2258fc839
pin "$host/@deepseek-ai/dsh-acp/lib/index.js" 5893cc3ae1972b5b5826d5847b72d67ed71b105af25ab9b2c50549af5ca0f214
rc=0
bwrap --die-with-parent --new-session --unshare-all --unshare-user --clearenv --uid 1000 --gid 1000 --cap-drop ALL \
    --ro-bind /usr /usr --symlink usr/bin /bin --symlink usr/sbin /sbin --symlink usr/lib /lib --symlink usr/lib64 /lib64 \
    --dir /etc --proc /proc --dev /dev --tmpfs /run --tmpfs /tmp --tmpfs /case --dir /app --dir /dsh \
    --ro-bind "$client" /app/node_modules --ro-bind "$host" /dsh/node_modules \
    --ro-bind "$suite/../../../gxde-aios-plugins/scripts/acp-session.mjs" /app/acp-session.mjs \
    --ro-bind "$suite/approved-effect.mjs" /app/approved-effect.mjs --ro-bind "$suite/drop-reply.mjs" /app/drop-reply.mjs \
    --ro-bind "$suite/approval-audit.mjs" /app/approval-audit.mjs --bind "$out" /evidence --chdir /app \
    --setenv PATH /dsh/node_modules/node/bin:/usr/bin:/bin --setenv LANG C.UTF-8 --setenv LC_ALL C.UTF-8 \
    --setenv HOME /case/profile --setenv USERPROFILE /case/profile --setenv DSH_HOME /case/profile/dsh \
    --setenv DSH_AGENTS_HOME /case/profile/agents --setenv XDG_CONFIG_HOME /case/config --setenv XDG_DATA_HOME /case/data \
    --setenv XDG_CACHE_HOME /case/cache --setenv XDG_STATE_HOME /case/state --setenv XDG_RUNTIME_DIR /case/run \
    --setenv TMPDIR /tmp --setenv CI true --setenv NO_COLOR 1 --setenv DSH_PERMISSION_MODE read-only \
    --setenv DSH_TELEMETRY_DISABLED 1 --setenv OTEL_SDK_DISABLED true \
    --setenv F114_PARENT_NET "$(readlink /proc/self/ns/net)" --setenv F114_PARENT_PID "$(readlink /proc/self/ns/pid)" \
    --setenv F114_PARENT_MNT "$(readlink /proc/self/ns/mnt)" \
    -- /usr/bin/setpriv --no-new-privs /bin/sh -ec '
      umask 077
      mkdir -p "$DSH_HOME" "$DSH_AGENTS_HOME" "$XDG_CONFIG_HOME" "$XDG_DATA_HOME" "$XDG_CACHE_HOME" "$XDG_STATE_HOME" "$XDG_RUNTIME_DIR" /case/project /case/neighbor
      for phase in hot cold; do
          code=0
          timeout -k 3s 75s node /app/approved-effect.mjs "$phase" "$1" || code=$?
          printf "%s\n" "$code" >"/evidence/$phase.exit"
          [ "$code" -eq 0 ] || exit "$code"
      done' f114 "$4" </dev/null >"$out/caller.stdout" 2>"$out/caller.stderr" || rc=$?
printf '%s\n' "$rc" >"$out/run.exit"
exit "$rc"

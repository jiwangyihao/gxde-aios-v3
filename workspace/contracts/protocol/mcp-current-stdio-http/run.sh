#!/bin/sh
# Usage: run.sh NODE_MODULES EMPTY_PRIVATE_OUTPUT preflight|stdio|streamable-http|legacy-sse [PRIVATE_TEMP_DIR]
# For a plain source export without Git metadata set F116_SOURCE_ARCHIVE=1. No checkout revision is claimed.
PATH=/usr/bin:/bin; export PATH
set -eu
umask 077
fail() { printf '%s\n' "$1" >&2; exit 2; }
[ "$#" -eq 3 ] || [ "$#" -eq 4 ] || fail 'expected modules, output, mode and optionally a private temporary directory'
mode=$3
case "$mode" in preflight|stdio|streamable-http|legacy-sse) ;; *) fail 'unknown transport check' ;; esac
suite=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd -P)
repo=$(CDPATH= cd -- "$suite/../../../.." && pwd -P)
product=$repo/workspace/gxde-aios-plugins
modules=$(realpath -e -- "$1" 2>/dev/null) || fail 'invalid dependency directory'
out=$(realpath -e -- "$2" 2>/dev/null) || fail 'invalid output directory'
host=$(dirname -- "$modules")
[ "$(basename -- "$modules")" = node_modules ] && [ -x "$modules/node/bin/node" ] || fail 'expected installed node_modules with its pinned Node'
[ -r "$product/test/context-host.mjs" ] || fail 'the baseline context helper and example are required'
owner_mode="$(id -u):700"
empty_private() {
    [ -d "$1" ] && [ "$(stat -c '%u:%a' -- "$1")" = "$owner_mode" ] || return 1
    child=$(find "$1" -mindepth 1 -maxdepth 1 -printf x -quit) || return 1
    [ -z "$child" ]
}
empty_private "$out" || fail 'output must be a fresh owned directory (0700)'
scratch=/tmp
if [ "$#" -eq 4 ]; then
    scratch=$(realpath -e -- "$4" 2>/dev/null) || fail 'invalid temporary directory'
    if [ "$scratch" != /tmp ]; then empty_private "$scratch" || fail 'temporary directory must be fresh and owned (0700)'; fi
fi
for path in "$out" "$scratch"; do
    case "$path/" in //|"$repo/"*|"$host/"*) fail 'writable paths must be outside the source and installation' ;; esac
done
case "$scratch/" in "$out/"*) fail 'temporary storage may not be inside output' ;; esac
if [ "$scratch" != /tmp ]; then
    case "$out/" in "$scratch/"*) fail 'output may not be inside private temporary storage' ;; esac
fi
src=/sandbox/source
work=/sandbox/work
runtime=/sandbox/runtime
output=/sandbox/out
rel=workspace/contracts/protocol/mcp-current-stdio-http
set --
if [ -f "$repo/f116-kit-manifest.json" ]; then
    kind=kit; head=
    set -- --ro-bind "$repo/f116-kit-manifest.json" "$src/f116-kit-manifest.json"
elif [ "${F116_SOURCE_ARCHIVE:-0}" = 1 ] && [ ! -e "$repo/.git" ]; then
    kind=archive; head=
else
    [ "$(git -C "$repo" rev-parse --show-toplevel 2>/dev/null)" = "$repo" ] || fail 'missing checkout or kit manifest'
    kind=checkout; head=$(git -C "$repo" rev-parse --verify HEAD)
fi
tmp=$(mktemp -d -- "$scratch/f116-XXXXXXXX")
trap 'rm -rf -- "$tmp"' EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
mkdir -m 700 -- "$tmp/work"
printf 'qa:x:1000:1000::%s/home:/bin/sh\n' "$work" > "$tmp/passwd"
printf '%s\n' 'qa:x:1000:' > "$tmp/group"
rc=0
/usr/bin/env -i PATH=/usr/bin:/bin /usr/bin/timeout -k 5s 60s /usr/bin/bwrap \
    --unshare-all --unshare-user --new-session --die-with-parent --clearenv --uid 1000 --gid 1000 --cap-drop ALL \
    --ro-bind /usr /usr --symlink usr/bin /bin --symlink usr/sbin /sbin --symlink usr/lib /lib --symlink usr/lib64 /lib64 \
    --proc /proc --dev /dev --tmpfs /tmp --tmpfs /run --dir /etc --ro-bind-try /etc/ld.so.cache /etc/ld.so.cache \
    --ro-bind "$tmp/passwd" /etc/passwd --ro-bind "$tmp/group" /etc/group --ro-bind "$host" "$runtime" \
    --ro-bind "$suite" "$src/$rel" --ro-bind "$product/examples/mcp-text" "$src/workspace/gxde-aios-plugins/examples/mcp-text" \
    --ro-bind "$product/test/context-host.mjs" "$src/workspace/gxde-aios-plugins/test/context-host.mjs" "$@" \
    --bind "$tmp/work" "$work" --bind "$out" "$output" --chdir "$work" \
    --setenv F116_ROOT "$work" --setenv F116_MODULES "$runtime/node_modules" --setenv F116_REPO "$src" \
    --setenv F116_OUT "$output" --setenv F116_MODE "$mode" --setenv F116_SOURCE_KIND "$kind" --setenv F116_CHECKOUT_HEAD "$head" \
    --setenv F116_PARENT_NET "$(readlink /proc/self/ns/net)" --setenv F116_PARENT_MNT "$(readlink /proc/self/ns/mnt)" \
    --setenv F116_PARENT_PID "$(readlink /proc/self/ns/pid)" --setenv PATH "$runtime/node_modules/node/bin:/usr/bin:/bin" \
    --setenv LANG C.UTF-8 --setenv LC_ALL C.UTF-8 --setenv NO_COLOR 1 --setenv CI true --setenv DSH_TELEMETRY_DISABLED 1 \
    --setenv OTEL_SDK_DISABLED true --setenv DO_NOT_TRACK 1 --setenv DSH_PERMISSION_MODE read-only -- \
    /usr/bin/setpriv --no-new-privs /bin/sh -ec '
        mkdir -m 700 home sample host
        ln -s "$F116_MODULES" node_modules
        printf "%s\n" "export const resolve = name => import.meta.resolve(name); export const load = name => import(name);" > resolver.mjs
        cd home
        export HOME="$PWD" USERPROFILE="$PWD" DSH_HOME="$PWD/dsh" DSH_AGENTS_HOME="$PWD/agents" TMPDIR=/tmp
        node="$F116_MODULES/node/bin/node"
        "$node" "$1/prepare.mjs"
        case "$F116_MODE" in preflight) exit 0 ;; stdio) file=stdio.mjs ;; streamable-http) file=http.mjs ;; legacy-sse) file=legacy.mjs ;; esac
        exec "$node" "$1/$file"
    ' f116 "$src/$rel" </dev/null || rc=$?
printf '%s\n' "$rc" > "$out/run.exit"
exit "$rc"
